import os

from aws_cdk import CfnOutput, RemovalPolicy, Stack
from aws_cdk import aws_bedrockagentcore as agentcore
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_assets as assets
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as subs
from constructs import Construct

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MONTHLY_TOKEN_LIMIT = 10000
MAX_TOKENS = 1000


class AgentStack(Stack):
    def __init__(self, scope: Construct, id: str, *, auth, model_id: str, alert_email: str, **kwargs):
        super().__init__(scope, id, **kwargs)

        # ---- 月間トークン使用量 (sub × 日本時間の年月) ----
        self.usage_table = dynamodb.TableV2(
            self, "UsageTable",
            partition_key=dynamodb.Attribute(name="sub", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="month", type=dynamodb.AttributeType.STRING),
            billing=dynamodb.Billing.on_demand(),
            removal_policy=RemovalPolicy.DESTROY,
        )

        # ---- アラート (80% / 100%) ----
        self.alert_topic = sns.Topic(self, "AlertTopic", display_name="Token usage alert")
        self.alert_topic.add_subscription(subs.EmailSubscription(alert_email))

        # ---- Runtime (直接コードデプロイ: scripts/build_agent.sh で build/agent.zip を作成) ----
        code = assets.Asset(self, "AgentCode", path=os.path.join(ROOT, "build", "agent.zip"))
        self.runtime = agentcore.Runtime(
            self, "Runtime",
            runtime_name="monthly_quota_agent",
            agent_runtime_artifact=agentcore.AgentRuntimeArtifact.from_s3(
                s3.Location(bucket_name=code.s3_bucket_name, object_key=code.s3_object_key),
                agentcore.AgentCoreRuntime.PYTHON_3_12,
                ["main.py"],
            ),
            authorizer_configuration=agentcore.RuntimeAuthorizerConfiguration.using_jwt(
                auth.discovery_url, allowed_clients=auth.allowed_clients),
            # 検証済みトークンから sub を取り出すため、Authorization ヘッダーをエージェントに渡す
            request_header_configuration=agentcore.RequestHeaderConfiguration(allowlisted_headers=["Authorization"]),
            environment_variables={
                "MODEL_ID": model_id,
                "MAX_TOKENS": str(MAX_TOKENS),
                "MONTHLY_TOKEN_LIMIT": str(MONTHLY_TOKEN_LIMIT),
                "USAGE_TABLE": self.usage_table.table_name,
                "ALERT_TOPIC_ARN": self.alert_topic.topic_arn,
                "USER_POOL_ID": auth.user_pool.user_pool_id,
            },
        )
        code.grant_read(self.runtime)

        # jp. 推論プロファイルと、その転送先 (東京・大阪) の基盤モデルに限定する
        self.runtime.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            resources=[
                f"arn:aws:bedrock:{self.region}:{self.account}:inference-profile/{model_id}",
                "arn:aws:bedrock:ap-northeast-1::foundation-model/anthropic.claude-haiku-4-5-*",
                "arn:aws:bedrock:ap-northeast-3::foundation-model/anthropic.claude-haiku-4-5-*",
            ],
        ))
        self.runtime.add_to_role_policy(iam.PolicyStatement(
            actions=["dynamodb:GetItem", "dynamodb:UpdateItem"], resources=[self.usage_table.table_arn]))
        self.runtime.add_to_role_policy(iam.PolicyStatement(
            actions=["sns:Publish"], resources=[self.alert_topic.topic_arn]))
        self.runtime.add_to_role_policy(iam.PolicyStatement(
            actions=["cognito-idp:AdminGetUser"], resources=[auth.user_pool.user_pool_arn]))

        CfnOutput(self, "RuntimeArn", value=self.runtime.agent_runtime_arn)
        CfnOutput(self, "UsageTableName", value=self.usage_table.table_name)
        CfnOutput(self, "AlertTopicArn", value=self.alert_topic.topic_arn)
        CfnOutput(self, "MonthlyTokenLimit", value=str(MONTHLY_TOKEN_LIMIT))
        CfnOutput(self, "AlertEmail", value=alert_email)
