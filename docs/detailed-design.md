# 詳細設計書

[基本設計書](./basic-design.md)の内容を実装レベルで説明します。

## 1. ディレクトリ構成

```
.
├── agent/                 # AgentCore Runtime で動くエージェント
│   ├── main.py            # エントリポイント。使用量の確認・加算、Bedrock の呼び出し
│   ├── auth.py            # Authorization ヘッダーからトークンと sub を取り出す
│   ├── quota.py           # 月キー、使用量の取得・加算、しきい値の判定
│   ├── alert.py           # SNS でアラートを送る
│   ├── requirements.txt   # Runtime にデプロイする依存関係
│   └── tests/
├── frontend/              # Streamlit アプリ (ECS Fargate)
│   ├── app.py             # チャット UI
│   ├── alb_auth.py        # ALB のヘッダーからトークンとユーザー情報を取り出す
│   ├── runtime_client.py  # Runtime の呼び出し
│   ├── Dockerfile
│   └── tests/
├── cdk/                   # AWS CDK (Python)
│   ├── app.py
│   ├── stacks/            # network / auth / agent / frontend
│   └── tests/
├── scripts/               # ビルド・運用・結合テスト
└── docs/
```

## 2. 処理の詳細

### 2.1 `agent/quota.py`

| 関数 / クラス | 内容 |
| --- | --- |
| `month_key(now)` | 日本時間の年月 (例: `2026-12`) を返す。毎月 1 日 0:00 JST で切り替わる |
| `crossed_thresholds(before, after, limit)` | 加算前に未満で、加算後に到達したしきい値 (80, 100) を返す |
| `UsageStore.get_total(sub, month)` | 今月の `totalTokens` を強い整合性で読む。失敗時は `QuotaUnavailable` |
| `UsageStore.add(sub, month, usage)` | `ADD` で加算し、加算後の `totalTokens` を返す |
| `UsageStore.mark_alerted(sub, month, percent)` | 条件付き更新で `alerted` にしきい値を追加する。すでに入っていれば `False` |

`mark_alerted` の条件式は `attribute_not_exists(alerted) OR NOT contains(alerted, :n)` です。同時に複数のリクエストが同じしきい値を超えても、追加に成功するのは 1 つだけです。

### 2.2 `agent/main.py` の処理

```python
@app.entrypoint
def invoke(payload, context):
    token = extract_bearer(context.request_headers)    # なければ unauthorized
    sub = sub_from_token(token)                        # 検証は Runtime の JWT authorizer が実施済み
    month = month_key()

    before = store.get_total(sub, month)               # 失敗したら quota_unavailable (fail-closed)

    if payload.get("action") == "get_usage":           # 画面表示用。LLM は呼ばない
        return {"ok": True, "usage": usage(before)}

    if before >= LIMIT:                                # LLM を呼ばずに拒否
        return {"ok": False, "error": "quota_exceeded", "usage": usage(before)}

    agent = build_agent()                              # BedrockModel + Strands Agent
    try:
        text = str(agent(payload["prompt"]))
    except MaxTokensReachedException:                  # 途中までの回答を返す
        text, truncated = partial_text(agent) + NOTE, True
    except Exception as e:
        error = type(e).__name__

    after = record_usage(...)                          # 失敗時も含め、消費したトークンを加算
    # しきい値を初めて超えたら、alerted を更新できたときだけ SNS に送る
    return {"ok": True, "text": text, "truncated": truncated, "usage": usage(after)}
```

- トークン数は `agent.event_loop_metrics.accumulated_usage` (`inputTokens` / `outputTokens` / `totalTokens`) を使う。
- 加算が失敗した場合は、回答を返したうえでログに残す。
- アラートの送信が失敗した場合は、ログに残してチャットは止めない。
- AWS のクライアント (DynamoDB / SNS / Cognito) は初回呼び出し時に 1 回だけ作る。

### 2.3 `agent/alert.py`

- `lookup_email()` が Cognito の `AdminGetUser` でメールアドレスを取得する。メールアドレスでサインインする User Pool では、ユーザー名が `sub` と同じ値になる。取得できない場合は「(取得できず)」とする。
- `send_alert()` が件名 `[トークン使用量] <しきい値>% 超過: <メールアドレス>` で SNS に `Publish` する。100% の場合は本文に「利用を停止した」旨を加える。

### 2.4 `frontend/`

| ファイル | 内容 |
| --- | --- |
| `alb_auth.py` | `x-amzn-oidc-accesstoken` からアクセストークンと `sub` を、`x-amzn-oidc-data` から `email` を取り出す。表示用のため署名検証はしない (アクセストークンは Runtime が検証する)。`x-amzn-oidc-data` は末尾にパディング (`=`) が付くため、外して付け直してからデコードする |
| `runtime_client.py` | `https://bedrock-agentcore.<region>.amazonaws.com/runtimes/<ARN をエンコード>/invocations?qualifier=DEFAULT` を Bearer 認証で呼ぶ。`invoke_runtime` (チャット) と `get_usage` (使用量の取得) |
| `app.py` | サイドバーにユーザーと使用量を表示。セッションの開始時に 1 回だけ `get_usage` を呼ぶ。チャットの応答の `usage` を `st.session_state` に保持して表示を更新する |

セッション ID は 33 文字以上が必要なため、UUID の hex を連結して生成します。

## 3. DynamoDB テーブル

| 項目 | 値 |
| --- | --- |
| キー | `sub` (S, パーティション)、`month` (S, ソート) |
| 課金 | オンデマンド |
| 削除ポリシー | `DESTROY` (`cdk destroy` でデータも削除される) |
| 属性 | `inputTokens` (N)、`outputTokens` (N)、`totalTokens` (N)、`alerted` (NS)、`updatedAt` (S) |

## 4. CDK

| スタック | 主なリソース |
| --- | --- |
| `RlNetwork` | VPC (2 AZ)、Public / Private サブネット、NAT Gateway 1 つ |
| `RlAuth` | Cognito User Pool (セルフサインアップ無効)、Cognito ドメイン、App Client 2 つ |
| `RlAgent` | AgentCore Runtime (直接コードデプロイ)、DynamoDB テーブル、SNS トピックとメール購読、Runtime の実行ロールの権限 |
| `RlFrontend` | ACM 証明書 (DNS 検証)、ALB、ECS クラスタ / Fargate サービス、Route 53 の A レコード |

### 4.1 設定値

| 設定 | 指定方法 | 内容 |
| --- | --- | --- |
| `domain_name` | `-c domain_name=...` または環境変数 `DOMAIN_NAME` | Route 53 のパブリックホストゾーンのドメイン |
| `allowed_cidr` | `-c allowed_cidr=...` または環境変数 `ALLOWED_CIDR` | ALB に接続を許可する送信元 IP (例: `203.0.113.10/32`) |
| `alert_email` | `-c alert_email=...` または環境変数 `ALERT_EMAIL` | アラートの送信先 |
| `host_name` | `cdk/cdk.json` (既定 `chat`) | アプリのホスト名。FQDN は `<host_name>.<domain_name>` |
| `model_id` | `cdk/cdk.json` | `jp.anthropic.claude-haiku-4-5-20251001-v1:0` |

アカウント ID は、AWS の認証情報から CDK が自動で解決します (`CDK_DEFAULT_ACCOUNT`)。リージョンは `ap-northeast-1` に固定しています。

### 4.2 Runtime の設定

| 項目 | 内容 |
| --- | --- |
| デプロイ方式 | 直接コードデプロイ。`scripts/build_agent.sh` が Linux ARM64 向けの依存関係を含む `build/agent.zip` を作り、CDK が S3 に配置する。エントリポイントは `main.py`、ランタイムは Python 3.12 |
| 認証 | Custom JWT。`discoveryUrl` と `allowedClients` (2 つの App Client) |
| ヘッダー | `requestHeaderAllowlist = ["Authorization"]` |
| 環境変数 | `MODEL_ID`、`MAX_TOKENS` (1000)、`MONTHLY_TOKEN_LIMIT` (10000)、`USAGE_TABLE`、`ALERT_TOPIC_ARN`、`USER_POOL_ID` |

### 4.3 Runtime の実行ロールの権限

| 権限 | リソース |
| --- | --- |
| `bedrock:InvokeModel`、`bedrock:InvokeModelWithResponseStream` | `jp.` 推論プロファイルと、転送先 (東京・大阪) の `anthropic.claude-haiku-4-5-*` 基盤モデル |
| `dynamodb:GetItem`、`dynamodb:UpdateItem` | 使用量テーブルのみ |
| `sns:Publish` | アラートトピックのみ |
| `cognito-idp:AdminGetUser` | 当該 User Pool のみ |

### 4.4 ALB と ECS

- ALB のセキュリティグループは、`allowed_cidr` からの 80 / 443 だけを許可する。アウトバウンドは、Fargate への 8501 番と、Cognito への 443 番。
- HTTPS リスナーのデフォルトアクションは、`authenticate-cognito` (スコープ `openid`、セッション 1 時間) の後に `forward`。HTTP リスナーは 443 へリダイレクトする。
- ターゲットグループのヘルスチェックは `/_stcore/health` (Streamlit のヘルスチェック)。
- Streamlit は ALB の背後で動かすため、`--server.enableCORS=false` と `--server.enableXsrfProtection=false` で起動する。

## 5. インタフェース

### 5.1 Streamlit → Runtime

| 項目 | 値 |
| --- | --- |
| ヘッダー | `Authorization: Bearer <アクセストークン>`、`X-Amzn-Bedrock-AgentCore-Runtime-Session-Id: <33〜256 文字>` |
| チャット | `{"prompt": "<文字列>"}` |
| 使用量の取得 | `{"action": "get_usage"}` |

### 5.2 Runtime の応答

| ケース | 応答 |
| --- | --- |
| 成功 | `{"ok": true, "text": "...", "truncated": false, "usage": {"month": "2026-12", "total": 1234, "limit": 10000}}` |
| 使用量の取得 | `{"ok": true, "usage": {...}}` (LLM は呼ばず、加算もしない) |
| 上限超過 | `{"ok": false, "error": "quota_exceeded", "usage": {...}}` |
| 使用量を確認できない | `{"ok": false, "error": "quota_unavailable"}` |
| トークンなし | `{"ok": false, "error": "unauthorized"}` (通常は Runtime が 401 を返し、ここには来ない) |
| その他 | `{"ok": false, "error": "internal", "message": "<例外名>"}` |

## 6. スクリプト

| スクリプト | 内容 |
| --- | --- |
| `scripts/build_agent.sh` | Runtime 用の `build/agent.zip` (Linux ARM64) を作る |
| `scripts/create_test_users.py` | Cognito にテストユーザー A / B を作る (招待メールなし、パスワードは自動生成して `.env.test` に保存) |
| `scripts/get_token.py` | テストユーザーのアクセストークンを出力する |
| `scripts/show_usage.py` | A / B の今月の使用量を表示する |
| `scripts/set_usage.py` | 今月 (または `--month` で指定した月) の使用量を書き換える。`--delete` で削除。アラートの記録も消える |
| `scripts/trial.py` | テストユーザーで Runtime を N 回呼び、結果と使用量を表示する |

## 7. テスト

### 7.1 単体テスト (`uv run pytest`)

AWS を呼ばず、ローカルで実行します。

| 対象 | 内容 |
| --- | --- |
| `agent/quota.py` | JST の月替わり、しきい値の判定、加算、ユーザー間・月間の独立、`alerted` の重複防止、DynamoDB 障害時の `QuotaUnavailable` |
| `agent/alert.py` | 80% / 100% の本文、メールアドレスの取得と SNS への送信 |
| `agent/main.py` | 回答と使用量、上限超過時に LLM を呼ばない、他ユーザーへの無影響、fail-closed、80% / 100% のアラートが 1 回ずつ、`max_tokens` で途中終了した場合の回答と加算、`get_usage` |
| `frontend/` | ALB ヘッダーの解析 (パディング付き JWT を含む)、Runtime の URL・ヘッダー・ペイロード |
| `cdk/` | ALB の SG が指定 IP のみ、HTTPS リスナーの認証アクション、ヘルスチェック、App Client の構成、DynamoDB のキー、SNS の購読、Runtime の設定と環境変数、IAM の対象リソースが限定されていること |

### 7.2 結合テスト (デプロイ後)

```bash
uv run pytest scripts/integration_tests -p no:cacheprovider --rootdir=. -c /dev/null
```

| ID | 内容 |
| --- | --- |
| IT-1 | ECS タスクが ALB のターゲットとして healthy |
| IT-2 | ALB の SG が指定 IP のみ許可 |
| IT-3 | HTTPS リスナーが `authenticate-cognito` → `forward` |
| IT-4 | DNS が ALB を指し、ACM 証明書が `ISSUED` |
| IT-5 | テストユーザー A / B が Cognito で認証でき、`sub` が異なる |
| IT-6 | DynamoDB テーブルが `ACTIVE`、SNS にメール購読がある |
| IT-7 | ユーザー A で Runtime を呼ぶと回答が返り、使用量が加算される |
| IT-8 | ユーザー B の使用量は独立している (A の使用量は変わらない) |
| IT-9 | トークンなしの呼び出しは 401 |
| IT-10 | `get_usage` が保存済みの値を返し、加算しない |

テストの前後で A / B の今月のレコードを退避・復元するため、テストが使用量を変えることはありません。ALB へのブラウザアクセスが必要な確認は、`README.md` の動作確認を参照してください。

## 8. 運用

| 項目 | 内容 |
| --- | --- |
| ログ | Runtime のログは CloudWatch Logs `/aws/bedrock-agentcore/runtimes/<runtime>-DEFAULT`。`sub`、結果、加算後の合計、アラートの送信を出力する (トークンは出力しない) |
| 上限の変更 | `cdk/stacks/agent_stack.py` の `MONTHLY_TOKEN_LIMIT` と `MAX_TOKENS` を変更して再デプロイする |
| コスト | NAT Gateway、ALB、Fargate は時間課金。DynamoDB はオンデマンド。Bedrock は従量課金 |
| 削除 | `cdk destroy --all`。DynamoDB のデータも削除される |
