# 基本設計書

ユーザー単位で月間トークン使用量を管理・制限する AI チャットアプリの基本設計です。

| 項目 | 内容 |
| --- | --- |
| 構成図 | [architecture.drawio](./architecture.drawio) |
| 詳細設計 | [detailed-design.md](./detailed-design.md) |

## 1. 目的と要件

AI チャットアプリで、ユーザーごとに 1 か月の LLM トークン使用量を管理し、上限を超えたら利用を止めます。

| 項目 | 内容 |
| --- | --- |
| 対象 | LLM のトークン使用量 (入力 + 出力)。リクエスト数は制限しない |
| 単位 | ユーザー (Cognito のユーザー。JWT の `sub` で識別) |
| 期間 | 1 か月。毎月 1 日 0:00 (日本時間) に 0 に戻る |
| 上限 | 10,000 トークン (全ユーザー共通。環境変数で変更可能) |
| 80% 超過時 | 管理者にアラートメールを送る |
| 100% 超過時 | 管理者にアラートメールを送り、そのユーザーの利用を停止する |
| 画面 | ログイン中のユーザーと、今月の使用量 / 上限を表示する |
| アクセス制限 | ALB のセキュリティグループで送信元 IP を限定する (WAF は使わない) |

## 2. 設計方針

- **使用量は自前で数える。** AgentCore Gateway のレート制限は、期間に `second` と `minute` しか指定できず、トークン数の制限は `minute` のみです。AgentCore Policy の temporal policies も時間窓の上限は 24 時間です。月単位の上限には使えないため、DynamoDB で使用量を保存します。
- **数える場所は AgentCore Runtime のエージェント。** LLM を呼ぶ経路がエージェントだけなので、エージェントで「呼ぶ前に確認、呼んだ後に加算」を行えば、すべての呼び出しを数えられます。トークン数は Strands Agents がモデルの応答から集計した値 (`accumulated_usage`) を使います。
- **ユーザーの識別は JWT の `sub`。** Runtime の Custom JWT authorizer が Cognito のアクセストークンを検証し、検証済みトークンの `sub` を使用量のキーにします。
- **LLM は Runtime から Amazon Bedrock を直接呼ぶ。** AgentCore Gateway は使いません。
- **使用量を確認できないときは止める (fail-closed)。**
- **AWS のマネージドサービスで構成し、IaC は AWS CDK (Python)。**

## 3. 構成

構成図: [architecture.drawio](./architecture.drawio)

| 構成要素 | 役割 |
| --- | --- |
| Amazon Cognito | ユーザー認証、アクセストークンの発行。ALB 用 (クライアントシークレットあり) とスクリプト用 (シークレットなし) の 2 つの App Client を持つ |
| ALB | HTTPS 終端、Cognito 認証 (`authenticate-cognito`)、送信元 IP の制限 (セキュリティグループ) |
| ECS Fargate + Streamlit | チャット UI。ログイン中のユーザーと使用量を表示する |
| Amazon Bedrock AgentCore Runtime + Strands Agents | JWT の検証、使用量の確認・加算、アラート送信、LLM の呼び出し |
| Amazon Bedrock (Claude Haiku 4.5) | 推論。`jp.` 推論プロファイル (東京・大阪) を使う |
| Amazon DynamoDB | ユーザー × 月の使用量を保存 |
| Amazon SNS | しきい値を超えたときに管理者へメールを送る |
| Route 53 / ACM | ALB の HTTPS 化 (ALB の Cognito 認証は HTTPS リスナーが必須) |
| VPC (NAT Gateway) | ALB (Public)、Fargate (Private)。Fargate から Cognito と AgentCore へ出るため NAT を使う |

リージョンは `ap-northeast-1` です。

### 3.1 通信の流れ

1. ユーザーが `https://chat.<ドメイン>/` にアクセスする。ALB のセキュリティグループが送信元 IP を検査する。
2. ALB が未認証のユーザーを Cognito のログイン画面に誘導する。
3. ログイン後、ALB が Cognito のアクセストークンとユーザー情報をヘッダーに付けて Streamlit に転送する。
4. Streamlit が、そのアクセストークンを Bearer JWT として Runtime に送る。
5. Runtime の JWT authorizer がトークンを検証する。検証に通ったリクエストだけがエージェントに届く。
6. エージェントが `sub` を取り出し、DynamoDB で使用量を確認し、Bedrock を呼び、使用量を加算し、必要ならアラートを送る。

## 4. 認証・ユーザー識別

| 項目 | 設計 |
| --- | --- |
| トークン | Cognito のアクセストークン (ID トークンは使わない) |
| ALB 用 App Client | クライアントシークレットあり (ALB の `authenticate-cognito` の要件)、認可コードフロー、スコープ `openid` |
| スクリプト用 App Client | シークレットなし、`ADMIN_USER_PASSWORD_AUTH` (結合テストと動作確認スクリプト用) |
| Runtime の authorizer | Custom JWT。`discoveryUrl` に Cognito の OIDC 設定、`allowedClients` に上記 2 つの App Client を登録 |
| ヘッダーの引き継ぎ | Runtime の `requestHeaderAllowlist` に `Authorization` を登録し、エージェントが検証済みトークンを受け取る |
| ユーザー識別子 | `sub` (ユーザーごとに不変で一意。メールアドレスは使わない) |
| 表示用のメールアドレス | ALB が付与する `x-amzn-oidc-data` ヘッダーの `email` クレーム |

Cognito のアクセストークンには `aud` クレームがなく `client_id` クレームがあるため、`allowedAudience` ではなく `allowedClients` で検証します。

## 5. 使用量の数え方

### 5.1 データ

DynamoDB テーブル (オンデマンド課金)

| 属性 | 例 | 説明 |
| --- | --- | --- |
| `sub` (パーティションキー) | `47144a48-...` | ユーザー (JWT の `sub`) |
| `month` (ソートキー) | `2026-12` | 対象月 (日本時間) |
| `inputTokens` / `outputTokens` / `totalTokens` | `1234` | 今月の累計 |
| `alerted` | `{80, 100}` | アラート送信済みのしきい値 (%)。同じ通知を何度も送らないため |
| `updatedAt` | ISO 8601 | 最終更新 |

- **月のリセット:** キーに `month` を含めるため、月が変わると新しいレコードになり、使用量は 0 から始まる。リセット用のバッチは不要。
- **加算:** DynamoDB の `ADD` で加算する。同じユーザーの同時リクエストでも数え漏れが出ない。
- **数える値:** Strands の `accumulated_usage.totalTokens` (入力 + 出力。キャッシュ分を含む)。1 回のチャットでエージェントが複数回モデルを呼んだ場合も合計される。

### 5.2 処理の流れ

```mermaid
sequenceDiagram
    autonumber
    participant ST as Streamlit
    participant RT as Runtime (エージェント)
    participant DB as DynamoDB
    participant LLM as Bedrock (Haiku 4.5)
    participant SNS as SNS

    ST->>RT: メッセージ (Bearer JWT)
    RT->>DB: GetItem(sub, 今月)
    alt totalTokens >= 月間上限
        RT-->>ST: quota_exceeded (使用量, 上限)
    else 上限未満
        RT->>LLM: 推論
        LLM-->>RT: 応答 + トークン数
        RT->>DB: UpdateItem ADD totalTokens
        DB-->>RT: 加算後の値
        opt しきい値 (80% / 100%) を初めて超えた (同じ月に 1 回だけ)
            RT->>DB: alerted にしきい値を追加 (未送信の場合のみ)
            RT->>SNS: アラート送信
        end
        RT-->>ST: 回答 + 今月の使用量
    end
```

ログイン直後の画面表示用に、LLM を呼ばず使用量だけを返す `get_usage` も用意しています (詳細設計書 5 章)。

### 5.3 仕様上の注意

- **最後の 1 回は上限を少し超えうる:** 呼び出し前に「上限未満か」を確認し、使った量は呼び出し後に加算するため。超過量は最大で 1 回分 (入力トークン + `MAX_TOKENS`)。同じユーザーが同時に複数送信した場合は、その分だけ超えうる。
- **途中で打ち切られた回答 (`max_tokens`) も加算する:** モデルはトークンを消費しているため。
- **DynamoDB に障害がある場合 (fail-closed):** 呼び出し前の確認に失敗したら推論を止め、「使用量を確認できないため利用できません」と表示する。呼び出し後の加算に失敗した場合は、回答は返したうえでエラーをログに残す (トークンは消費済みで、回答を捨てても戻らないため)。

## 6. アラートと利用停止

| しきい値 | アラート | 利用停止 |
| --- | --- | --- |
| 80% (8,000 トークン) | あり | なし |
| 100% (10,000 トークン) | あり | あり (次のチャットから。来月 1 日 0:00 JST に自動解除) |

| 項目 | 内容 |
| --- | --- |
| 方法 | SNS トピック → メール。デプロイ後に届く購読確認メールのリンクを押す必要がある |
| 重複防止 | `alerted` 属性に条件付きで追加できたときだけ送る。同じ月・同じしきい値では 1 回だけ |
| 内容 | ユーザーのメールアドレス (Cognito の `AdminGetUser` で取得)、`sub`、月、使用量、上限、しきい値 |
| 送信失敗時 | ログに出力し、チャットの応答は止めない |

## 7. UI

| 状態 | 表示 |
| --- | --- |
| サイドバー | ログイン中のユーザーのメールアドレスと `sub`、今月の使用量 / 上限 |
| 通常 | 回答の下に「今月の使用量: 1,234 / 10,000 トークン」 |
| ログイン直後 | Runtime から今月の使用量を取得して表示する (チャット前でも見える) |
| 上限超過 | 「今月の利用上限に達しました (10,234 / 10,000 トークン)。来月 1 日に再開します」。LLM は呼ばない |
| 使用量を確認できない | 「使用量を確認できないため利用できません」 |
| 回答が `max_tokens` で切れた | 回答の末尾に「(max_tokens に達したため途中で打ち切られました)」 |

## 8. セキュリティ

| 項目 | 設計 |
| --- | --- |
| 送信元 IP | ALB のセキュリティグループで、指定した IP (CIDR) の 80 / 443 だけを許可する。80 は 443 にリダイレクト |
| 認証 | ALB (Cognito) と、Runtime の JWT 検証の二重 |
| ECS | ALB のセキュリティグループからの 8501 番だけを受け付ける。Private サブネットに配置 |
| 最小権限 | Runtime の実行ロールは、Bedrock の対象モデルとプロファイル、DynamoDB の対象テーブル (`GetItem` / `UpdateItem`)、SNS の対象トピック、Cognito の対象 User Pool (`AdminGetUser`) に限定する |
| シークレット | トークンやパスワードをログに出力しない。テストユーザーのパスワードはローカルの `.env.test` に保存する (Git 管理外) |
| ユーザー作成 | セルフサインアップは無効。管理者が作成する |

## 9. 前提条件

| 項目 | 内容 |
| --- | --- |
| AWS | Claude Haiku 4.5 を Amazon Bedrock で利用できるアカウント (`jp.anthropic.claude-haiku-4-5-20251001-v1:0`)。Amazon Bedrock AgentCore が使える `ap-northeast-1` |
| ドメイン | Route 53 のパブリックホストゾーンを持つドメイン (ALB の HTTPS 化と Cognito 認証のため) |
| ツール | uv、Node.js、Docker (Streamlit のイメージのビルド)、AWS CDK のブートストラップ済みのアカウント |
