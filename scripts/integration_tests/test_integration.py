"""結合テスト IT-1〜IT-10 (デプロイ後に実行)。実行: uv run pytest scripts/integration_tests -p no:cacheprovider --rootdir=. -c /dev/null"""
import sys

import boto3
import httpx
import pytest

sys.path.insert(0, "scripts")
sys.path.insert(0, "frontend")
import usage_lib  # noqa: E402
from common import REGION, get_token, stack_outputs  # noqa: E402
from runtime_client import build_url, get_usage, invoke_runtime, new_session_id  # noqa: E402


@pytest.fixture(scope="session")
def out():
    return stack_outputs("RlAuth", "RlAgent", "RlFrontend")


@pytest.fixture(scope="session", autouse=True)
def reset_usage():
    """テスト中は A / B の今月の使用量を 0 から始め、終了後にテスト前のレコードへ戻す。"""
    saved = {u: usage_lib.get_usage(u) for u in ("A", "B")}
    for u in ("A", "B"):
        usage_lib.delete_usage(u)
    yield
    for u, item in saved.items():
        if item:
            usage_lib.table().put_item(Item=item)
        else:
            usage_lib.delete_usage(u)


def elb():
    return boto3.client("elbv2", region_name=REGION)


def test_it1_target_healthy(out):
    th = elb().describe_target_health(TargetGroupArn=out["TargetGroupArn"])["TargetHealthDescriptions"]
    assert th and all(t["TargetHealth"]["State"] == "healthy" for t in th)


def test_it2_alb_sg_ingress_only_allowed_ip(out):
    allowed_cidr = out["AllowedCidr"]
    sg = boto3.client("ec2", region_name=REGION).describe_security_groups(GroupIds=[out["AlbSecurityGroupId"]])["SecurityGroups"][0]
    ranges = [r["CidrIp"] for p in sg["IpPermissions"] for r in p["IpRanges"]]
    assert ranges and set(ranges) == {allowed_cidr}
    assert not any(p["UserIdGroupPairs"] or p["Ipv6Ranges"] for p in sg["IpPermissions"])


def test_it3_https_listener_actions(out):
    lbs = elb().describe_load_balancers()["LoadBalancers"]
    sg = out["AlbSecurityGroupId"]
    lb = next(l for l in lbs if sg in l.get("SecurityGroups", []))
    listener = next(l for l in elb().describe_listeners(LoadBalancerArn=lb["LoadBalancerArn"])["Listeners"] if l["Port"] == 443)
    assert [a["Type"] for a in sorted(listener["DefaultActions"], key=lambda a: a["Order"])] == ["authenticate-cognito", "forward"]


def test_it4_dns_and_certificate(out):
    lbs = elb().describe_load_balancers()["LoadBalancers"]
    lb = next(l for l in lbs if out["AlbSecurityGroupId"] in l.get("SecurityGroups", []))
    fqdn = out["Fqdn"]
    r53 = boto3.client("route53")
    zone = r53.list_hosted_zones_by_name(DNSName=fqdn.split(".", 1)[1], MaxItems="1")["HostedZones"][0]["Id"]
    rec = next(r for r in r53.list_resource_record_sets(HostedZoneId=zone)["ResourceRecordSets"]
               if r["Name"] == f"{fqdn}." and r["Type"] == "A")
    assert rec["AliasTarget"]["DNSName"].lower().rstrip(".").endswith(lb["DNSName"].lower())
    acm = boto3.client("acm", region_name=REGION)
    certs = [c for c in acm.list_certificates()["CertificateSummaryList"] if c["DomainName"] == fqdn]
    assert certs and acm.describe_certificate(CertificateArn=certs[0]["CertificateArn"])["Certificate"]["Status"] == "ISSUED"


def test_it5_cognito_users_authenticate():
    import base64, json  # noqa: E401

    def sub(tok):
        p = tok.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))["sub"]

    a, b = sub(get_token("A")), sub(get_token("B"))
    assert a != b


def test_it6_usage_table_and_alert_topic(out):
    ddb = boto3.client("dynamodb", region_name=REGION)
    assert ddb.describe_table(TableName=out["UsageTableName"])["Table"]["TableStatus"] == "ACTIVE"
    subs = boto3.client("sns", region_name=REGION).list_subscriptions_by_topic(TopicArn=out["AlertTopicArn"])["Subscriptions"]
    assert any(s["Protocol"] == "email" and s["Endpoint"] == out["AlertEmail"] for s in subs)


def _runtime(out, token, prompt="1+1は？数字だけ答えて"):
    return invoke_runtime(region=REGION, runtime_arn=out["RuntimeArn"], token=token, session_id=new_session_id(), prompt=prompt)


def test_it7_runtime_user_a_counts_usage(out):
    res = _runtime(out, get_token("A"))
    assert res.get("ok") is True and res["text"], res
    assert res["usage"]["total"] > 0 and res["usage"]["limit"] == 10000
    assert int(usage_lib.get_usage("A")["totalTokens"]) == res["usage"]["total"]


def test_it8_runtime_user_b_independent_of_a(out):
    a_before = int(usage_lib.get_usage("A").get("totalTokens", 0))
    res = _runtime(out, get_token("B"))
    assert res.get("ok") is True and res["text"], res
    assert int(usage_lib.get_usage("B")["totalTokens"]) == res["usage"]["total"] > 0
    assert int(usage_lib.get_usage("A").get("totalTokens", 0)) == a_before


def test_it10_get_usage_returns_stored_total_without_llm(out):
    usage_lib.set_usage("A", 4321)
    res = get_usage(region=REGION, runtime_arn=out["RuntimeArn"], token=get_token("A"), session_id=new_session_id())
    assert res == {"ok": True, "usage": {"month": res["usage"]["month"], "total": 4321, "limit": 10000}}
    assert int(usage_lib.get_usage("A")["totalTokens"]) == 4321   # LLM を呼ばず、加算もしない


def test_it9_runtime_without_token_is_401(out):
    r = httpx.post(build_url(REGION, out["RuntimeArn"]), json={"prompt": "hi"},
                   headers={"X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": new_session_id()}, timeout=30)
    assert r.status_code == 401
