import httpx
import runtime_client as rc

ARN = "arn:aws:bedrock-agentcore:ap-northeast-1:123456789012:runtime/my_agent-AbC123"


def test_build_url_encodes_arn():
    url = rc.build_url("ap-northeast-1", ARN)
    assert url.startswith("https://bedrock-agentcore.ap-northeast-1.amazonaws.com/runtimes/arn%3Aaws%3Abedrock-agentcore")
    assert url.endswith("/invocations?qualifier=DEFAULT")


def test_session_id_length():
    assert 33 <= len(rc.new_session_id()) <= 256


def test_invoke_runtime_sends_bearer_and_session(monkeypatch):
    seen = {}

    def fake_post(url, json, headers, timeout):
        seen.update(url=url, json=json, headers=headers)
        return httpx.Response(200, json={"ok": True, "text": "hello"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(rc.httpx, "post", fake_post)
    res = rc.invoke_runtime(region="ap-northeast-1", runtime_arn=ARN, token="T", session_id="S" * 33, prompt="hi")
    assert res == {"ok": True, "text": "hello"}
    assert seen["headers"]["Authorization"] == "Bearer T"
    assert seen["headers"]["X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"] == "S" * 33
    assert seen["json"] == {"prompt": "hi"}


def test_get_usage_sends_action_payload(monkeypatch):
    seen = {}

    def fake_post(url, json, headers, timeout):
        seen.update(json=json, headers=headers)
        return httpx.Response(200, json={"ok": True, "usage": {"total": 5}}, request=httpx.Request("POST", url))

    monkeypatch.setattr(rc.httpx, "post", fake_post)
    res = rc.get_usage(region="ap-northeast-1", runtime_arn=ARN, token="T", session_id="S" * 33)
    assert res["usage"]["total"] == 5
    assert seen["json"] == {"action": "get_usage"}
    assert seen["headers"]["Authorization"] == "Bearer T"
