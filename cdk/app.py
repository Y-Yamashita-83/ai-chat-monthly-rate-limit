import os

import aws_cdk as cdk
from stacks.agent_stack import AgentStack
from stacks.auth_stack import AuthStack
from stacks.frontend_stack import FrontendStack
from stacks.network_stack import NetworkStack

REGION = "ap-northeast-1"  # Claude Haiku 4.5 の jp. 推論プロファイル (東京・大阪) を使うため固定

app = cdk.App()


def setting(context_key: str, env_var: str) -> str:
    """CDK のコンテキスト (-c キー=値) か、環境変数から必須の設定値を取得する。"""
    value = app.node.try_get_context(context_key) or os.environ.get(env_var)
    if not value:
        raise SystemExit(f"設定がありません: コンテキスト `{context_key}` (-c {context_key}=...) か環境変数 {env_var} を指定してください")
    return value


account = os.environ.get("CDK_DEFAULT_ACCOUNT")
if not account:
    raise SystemExit("AWS の認証情報を設定してください (CDK_DEFAULT_ACCOUNT を解決できません)")
env = cdk.Environment(account=account, region=REGION)

domain = setting("domain_name", "DOMAIN_NAME")  # Route 53 のパブリックホストゾーンのドメイン
allowed_cidr = setting("allowed_cidr", "ALLOWED_CIDR")  # ALB に接続を許可する送信元 IP (例: 203.0.113.10/32)
alert_email = setting("alert_email", "ALERT_EMAIL")  # しきい値超過のアラートの送信先
fqdn = f"{app.node.try_get_context('host_name')}.{domain}"

network = NetworkStack(app, "RlNetwork", env=env)
auth = AuthStack(app, "RlAuth", fqdn=fqdn, env=env)
agent = AgentStack(app, "RlAgent", auth=auth, model_id=app.node.try_get_context("model_id"),
                   alert_email=alert_email, env=env)
FrontendStack(
    app, "RlFrontend",
    vpc=network.vpc, auth=auth, runtime_arn=agent.runtime.agent_runtime_arn,
    domain_name=domain, fqdn=fqdn, allowed_cidr=allowed_cidr, env=env,
)
app.synth()
