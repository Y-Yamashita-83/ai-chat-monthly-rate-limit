# AI チャット: ユーザー単位の月間トークン使用量制限

AI チャットアプリで、**ユーザーごとに 1 か月の LLM トークン使用量を管理し、上限を超えたら利用を止める**サンプルです。

- 上限は 1 ユーザーあたり月 10,000 トークン (入力 + 出力)。毎月 1 日 0:00 (日本時間) に 0 に戻ります。
- 使用量が 80% を超えたら管理者にアラートメール、100% を超えたらアラートメールを送って、そのユーザーの利用を停止します。
- チャット画面に、ログイン中のユーザーと今月の使用量を表示します。

## 構成

構成図: [docs/architecture.drawio](docs/architecture.drawio) (draw.io で開きます)

| 役割 | サービス |
| --- | --- |
| 認証 | Amazon Cognito |
| チャット UI | ALB + ECS Fargate + Streamlit (ALB が Cognito 認証と送信元 IP の制限を行う) |
| AI エージェント | Amazon Bedrock AgentCore Runtime + Strands Agents |
| LLM | Amazon Bedrock (Claude Haiku 4.5) |
| 使用量の保存 | Amazon DynamoDB (ユーザー × 月) |
| アラート | Amazon SNS (メール) |
| IaC | AWS CDK (Python) |

Runtime が Cognito のアクセストークンを検証し、トークンの `sub` ごとに、LLM を呼ぶ前に使用量を確認し、呼んだ後にトークン数を加算します。詳しくは [基本設計書](docs/basic-design.md) と [詳細設計書](docs/detailed-design.md) を参照してください。

## 事前に準備するもの

| 項目 | 内容 |
| --- | --- |
| AWS アカウント | リージョン `ap-northeast-1` (東京) を使います。CDK のブートストラップ (`cdk bootstrap`) が済んでいること |
| Amazon Bedrock | Claude Haiku 4.5 (推論プロファイル `jp.anthropic.claude-haiku-4-5-20251001-v1:0`) を利用できること |
| ドメイン | Route 53 のパブリックホストゾーンを持つドメイン。ALB の HTTPS 化と Cognito 認証に使います |
| 送信元 IP | チャット画面にアクセスする端末のグローバル IP (例: `203.0.113.10/32`)。この IP 以外は ALB に接続できません |
| メールアドレス | アラートの送信先 |
| ツール | [uv](https://docs.astral.sh/uv/)、Node.js (`.nvmrc` 参照)、Docker (Streamlit のイメージのビルド)、AWS CLI (認証情報の設定済み) |

## デプロイ

```bash
# 1. 設定 (環境固有の値)
export DOMAIN_NAME=example.com          # Route 53 のホストゾーンのドメイン。アプリは chat.<ドメイン> になります
export ALLOWED_CIDR=203.0.113.10/32     # アクセスを許可する送信元 IP
export ALERT_EMAIL=alerts@example.com   # アラートの送信先

# 2. 依存関係と Runtime 用パッケージ (Linux ARM64) の作成
uv sync
./scripts/build_agent.sh

# 3. デプロイ
(cd cdk && npm install && npx cdk deploy --all)

# 4. テストユーザー A / B の作成 (パスワードは自動生成して .env.test に保存されます)
uv run python scripts/create_test_users.py
```

設定は `-c domain_name=... -c allowed_cidr=... -c alert_email=...` でも指定できます。`cdk deploy` と `cdk destroy` の両方で、同じ値が必要です。

デプロイ後に、アラートの送信先に **SNS の購読確認メール**が届きます。メール内のリンクを押すまでアラートは届きません。

テストユーザーのメールアドレスは、既定で `user-a@example.com` / `user-b@example.com` です。変更するときは、`create_test_users.py` の実行前に `TEST_USER_A_EMAIL` / `TEST_USER_B_EMAIL` を設定します。招待メールは送られないため、実在しないアドレスでも構いません。

## 使い方

1. ブラウザで `https://chat.<ドメイン>/` を開き、テストユーザーのメールアドレスと `.env.test` のパスワードでログインします。
2. チャットを送ります。回答の下とサイドバーに、今月の使用量が表示されます。

### 使用量の確認と変更

月末を待たずに動作を確認できるよう、使用量を直接操作するスクリプトがあります。

```bash
uv run python scripts/show_usage.py             # A / B の今月の使用量
uv run python scripts/set_usage.py A 7990       # A の今月の使用量を 7,990 にする (アラートの記録も消える)
uv run python scripts/set_usage.py A --delete   # A の今月の使用量を 0 に戻す
uv run python scripts/trial.py A 3 0.5          # ユーザー A で 3 回チャットを呼ぶ
```

| 確認したいこと | 手順 |
| --- | --- |
| 80% のアラート | `set_usage.py A 7990` のあとに、A でチャットする → アラートメールが 1 回届く |
| 100% の利用停止 | `set_usage.py A 9990` のあとに、A でチャットを 2 回送る → 1 回目は回答が返りアラートが届き、2 回目は上限超過のメッセージが出る |
| 他のユーザーへの無影響 | A が上限超過の間に、B でチャットする → 普通に使える |
| 月替わり | `set_usage.py A 9990 --month <先月 (例: 2026-11)>` のあとに、今月分を `--delete` で消して A でチャットする → 0 から数え直される |

## テスト

```bash
# 単体テスト (AWS は呼びません)
uv run pytest -q

# 結合テスト (デプロイ後。A / B の今月の使用量は退避して、終了後に復元されます)
uv run pytest scripts/integration_tests -p no:cacheprovider --rootdir=. -c /dev/null
```

## 設定の変更

| 変更したいこと | 場所 |
| --- | --- |
| 月間の上限 (既定 10,000 トークン) | `cdk/stacks/agent_stack.py` の `MONTHLY_TOKEN_LIMIT` |
| 1 回の回答の最大トークン数 (既定 1,000) | `cdk/stacks/agent_stack.py` の `MAX_TOKENS` |
| アラートのしきい値 (既定 80% / 100%) | `agent/quota.py` の `ALERT_PERCENTS` |
| アプリのホスト名 (既定 `chat`) | `cdk/cdk.json` の `host_name` |

変更後は、`./scripts/build_agent.sh` を実行してから `cdk deploy --all` を実行します。

## 注意

- 使用量は呼び出し後に加算するため、最後の 1 回は上限を少し超えます (最大で 1 回分の入力 + `MAX_TOKENS`)。
- NAT Gateway、ALB、Fargate は時間課金です。使わないときは削除してください。
- このサンプルは動作確認用のため、AWS WAF を使っていません。アクセス制限は、ALB のセキュリティグループによる送信元 IP の制限と、Cognito 認証だけです。**本番環境で使う場合は、ALB に AWS WAF を導入することを推奨します。**
- ログアウトボタンはありません。ユーザーを切り替えるときは、ブラウザのシークレットウィンドウを閉じて開き直すか、`chat.<ドメイン>` と Cognito ドメインの Cookie を削除してください。

## 削除

```bash
(cd cdk && npx cdk destroy --all)   # DynamoDB のデータも削除されます
```

## ライセンス

[MIT License](LICENSE)
