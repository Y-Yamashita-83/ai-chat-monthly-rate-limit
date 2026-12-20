import json
import os

import aws_cdk as cdk
import pytest
from aws_cdk.assertions import Match, Template
from stacks.agent_stack import AgentStack
from stacks.auth_stack import AuthStack
from stacks.frontend_stack import FrontendStack
from stacks.network_stack import NetworkStack

ENV = cdk.Environment(account="123456789012", region="ap-northeast-1")
CIDR = "203.0.113.10/32"
ALERT_EMAIL = "alerts@example.com"
MODEL = "jp.anthropic.claude-haiku-4-5-20251001-v1:0"


@pytest.fixture(scope="module")
def templates():
    # Asset のダミー zip (本物は scripts/build_agent.sh で作成)
    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    os.makedirs(os.path.join(root, "build"), exist_ok=True)
    zp = os.path.join(root, "build", "agent.zip")
    if not os.path.exists(zp):
        open(zp, "wb").write(b"PK\x05\x06" + b"\x00" * 18)

    app = cdk.App()
    net = NetworkStack(app, "N", env=ENV)
    auth = AuthStack(app, "A", fqdn="chat.example.com", env=ENV)
    agent = AgentStack(app, "G", auth=auth, model_id=MODEL, alert_email=ALERT_EMAIL, env=ENV)
    fe = FrontendStack(app, "F", vpc=net.vpc, auth=auth, runtime_arn=agent.runtime.agent_runtime_arn,
                       domain_name="example.com", fqdn="chat.example.com", allowed_cidr=CIDR, env=ENV)
    return {"auth": Template.from_stack(auth), "agent": Template.from_stack(agent), "fe": Template.from_stack(fe)}


# ---- Frontend / Auth (前版から変更なし) ----

def test_alb_sg_only_allowed_ip(templates):
    sgs = templates["fe"].find_resources(
        "AWS::EC2::SecurityGroup", {"Properties": {"GroupDescription": "ALB: allowed source IP only"}})
    assert len(sgs) == 1
    ingress = list(sgs.values())[0]["Properties"]["SecurityGroupIngress"]
    assert ingress and all(r["CidrIp"] == CIDR for r in ingress)
    assert {r["FromPort"] for r in ingress} == {80, 443}


def test_https_listener_authenticates_with_cognito_then_forwards(templates):
    templates["fe"].has_resource_properties("AWS::ElasticLoadBalancingV2::Listener", {
        "Port": 443,
        "DefaultActions": [
            Match.object_like({"Type": "authenticate-cognito", "Order": 1}),
            Match.object_like({"Type": "forward", "Order": 2}),
        ],
    })


def test_target_group_health_check(templates):
    templates["fe"].has_resource_properties("AWS::ElasticLoadBalancingV2::TargetGroup", {
        "HealthCheckPath": "/_stcore/health", "Port": 8501})


def test_alb_client_has_secret_and_cli_client_does_not(templates):
    clients = templates["auth"].find_resources("AWS::Cognito::UserPoolClient")
    assert sorted(bool(c["Properties"].get("GenerateSecret")) for c in clients.values()) == [False, True]


# ---- Agent (月間クォータ版) ----

def test_usage_table_keys(templates):
    templates["agent"].has_resource_properties("AWS::DynamoDB::GlobalTable", {
        "KeySchema": [{"AttributeName": "sub", "KeyType": "HASH"}, {"AttributeName": "month", "KeyType": "RANGE"}],
        "BillingMode": "PAY_PER_REQUEST",
    })


def test_alert_email_subscription(templates):
    templates["agent"].has_resource_properties("AWS::SNS::Subscription", {
        "Protocol": "email", "Endpoint": ALERT_EMAIL})


def test_runtime_env_and_jwt(templates):
    templates["agent"].has_resource_properties("AWS::BedrockAgentCore::Runtime", {
        "RequestHeaderConfiguration": {"RequestHeaderAllowlist": ["Authorization"]},
        "AuthorizerConfiguration": {"CustomJWTAuthorizer": Match.object_like({"DiscoveryUrl": Match.any_value()})},
        "EnvironmentVariables": Match.object_like({
            "MODEL_ID": MODEL, "MAX_TOKENS": "1000", "MONTHLY_TOKEN_LIMIT": "10000",
            "USAGE_TABLE": Match.any_value(), "ALERT_TOPIC_ARN": Match.any_value(), "USER_POOL_ID": Match.any_value(),
        }),
    })


def _statements(templates):
    stmts = []
    for p in templates["agent"].find_resources("AWS::IAM::Policy").values():
        stmts += p["Properties"]["PolicyDocument"]["Statement"]
    return stmts


def _actions(s):
    a = s["Action"]
    return a if isinstance(a, list) else [a]


def test_runtime_role_bedrock_limited_to_haiku(templates):
    st = next(s for s in _statements(templates) if "bedrock:InvokeModel" in _actions(s))
    res = json.dumps(st["Resource"])
    assert "claude-haiku-4-5" in res and '"*"' not in res


def test_runtime_role_dynamodb_sns_cognito_scoped(templates):
    stmts = _statements(templates)
    ddb = next(s for s in stmts if "dynamodb:UpdateItem" in _actions(s))
    assert sorted(_actions(ddb)) == ["dynamodb:GetItem", "dynamodb:UpdateItem"] and ddb["Resource"] != "*"
    assert next(s for s in stmts if _actions(s) == ["sns:Publish"])["Resource"] != "*"
    assert next(s for s in stmts if _actions(s) == ["cognito-idp:AdminGetUser"])["Resource"] != "*"
