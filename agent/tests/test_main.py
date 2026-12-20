import base64
import json
from types import SimpleNamespace

import main
import pytest
from quota import QuotaUnavailable, UsageStore
from strands.types.exceptions import MaxTokensReachedException
from test_quota import FakeTable


def _jwt(sub):
    seg = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode()).decode().rstrip("=")
    return f"h.{seg}.s"


def ctx(sub="user-a"):
    return SimpleNamespace(request_headers={"Authorization": f"Bearer {_jwt(sub)}"})


class FakeSns:
    def __init__(self):
        self.sent = []

    def publish(self, **kw):
        self.sent.append(kw)


class FakeCognito:
    def admin_get_user(self, UserPoolId, Username):
        return {"UserAttributes": [{"Name": "email", "Value": f"{Username}@example"}]}


def make_agent(tokens: int, text="answer", raise_exc=None, called=None):
    class FakeAgent:
        def __init__(self):
            self.messages = [{"role": "assistant", "content": [{"text": "途中まで"}]}]
            self.event_loop_metrics = SimpleNamespace(accumulated_usage={
                "inputTokens": tokens // 2, "outputTokens": tokens - tokens // 2, "totalTokens": tokens})

        def __call__(self, prompt):
            if called is not None:
                called.append(prompt)
            if raise_exc:
                raise raise_exc
            return text

    return FakeAgent


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("MONTHLY_TOKEN_LIMIT", "10000")
    monkeypatch.setenv("ALERT_TOPIC_ARN", "arn:topic")
    monkeypatch.setenv("USER_POOL_ID", "pool")
    monkeypatch.setattr(main, "month_key", lambda: "2026-12")
    c = {"store": UsageStore(FakeTable()), "sns": FakeSns(), "cognito": FakeCognito()}
    monkeypatch.setattr(main, "clients", lambda: c)
    return c


def use_agent(monkeypatch, **kw):
    cls = make_agent(**kw)
    monkeypatch.setattr(main, "build_agent", cls)


def test_success_returns_answer_and_usage(env, monkeypatch):
    use_agent(monkeypatch, tokens=30)
    res = main.invoke({"prompt": "hi"}, ctx())
    assert res == {"ok": True, "text": "answer", "truncated": False,
                   "usage": {"month": "2026-12", "total": 30, "limit": 10000}}
    assert env["store"].get_total("user-a", "2026-12") == 30
    assert env["store"].get_total("user-b", "2026-12") == 0


def test_over_limit_does_not_call_model(env, monkeypatch):
    env["store"].add("user-a", "2026-12", {"totalTokens": 10000})
    called = []
    use_agent(monkeypatch, tokens=30, called=called)
    res = main.invoke({"prompt": "hi"}, ctx())
    assert res["ok"] is False and res["error"] == "quota_exceeded"
    assert res["usage"]["total"] == 10000
    assert called == []


def test_other_user_unaffected_when_one_is_over_limit(env, monkeypatch):
    env["store"].add("user-a", "2026-12", {"totalTokens": 10500})
    use_agent(monkeypatch, tokens=30)
    assert main.invoke({"prompt": "hi"}, ctx("user-b"))["ok"] is True


def test_quota_unavailable_is_fail_closed(env, monkeypatch):
    def broken(sub, month):
        raise QuotaUnavailable()

    monkeypatch.setattr(env["store"], "get_total", broken)
    called = []
    use_agent(monkeypatch, tokens=30, called=called)
    assert main.invoke({"prompt": "hi"}, ctx()) == {"ok": False, "error": "quota_unavailable"}
    assert called == []


def test_alert_80_then_100_each_once(env, monkeypatch):
    env["store"].add("user-a", "2026-12", {"totalTokens": 7900})
    use_agent(monkeypatch, tokens=200)
    main.invoke({"prompt": "q"}, ctx())               # 7900 -> 8100: 80%
    main.invoke({"prompt": "q"}, ctx())               # 8100 -> 8300: なし
    assert [m["Subject"].split()[1] for m in env["sns"].sent] == ["80%"]

    env["store"].add("user-a", "2026-12", {"totalTokens": 1650})   # 9950
    main.invoke({"prompt": "q"}, ctx())               # 9950 -> 10150: 100%
    assert [m["Subject"].split()[1] for m in env["sns"].sent] == ["80%", "100%"]
    assert main.invoke({"prompt": "q"}, ctx())["error"] == "quota_exceeded"
    assert len(env["sns"].sent) == 2


def test_max_tokens_returns_partial_text_and_counts_usage(env, monkeypatch):
    use_agent(monkeypatch, tokens=256, raise_exc=MaxTokensReachedException("max"))
    res = main.invoke({"prompt": "q"}, ctx())
    assert res["ok"] is True and res["truncated"] is True and res["text"].startswith("途中まで")
    assert res["usage"]["total"] == 256


def test_missing_token():
    assert main.invoke({"prompt": "q"}, SimpleNamespace(request_headers={})) == {"ok": False, "error": "unauthorized"}


def test_build_agent_uses_bedrock_model(monkeypatch):
    monkeypatch.setenv("MODEL_ID", "jp.anthropic.claude-haiku-4-5-20251001-v1:0")
    agent = main.build_agent()
    assert agent.model.config["model_id"] == "jp.anthropic.claude-haiku-4-5-20251001-v1:0"


def test_get_usage_action_returns_total_without_calling_model(env, monkeypatch):
    env["store"].add("user-a", "2026-12", {"totalTokens": 1234})
    called = []
    use_agent(monkeypatch, tokens=30, called=called)
    res = main.invoke({"action": "get_usage"}, ctx())
    assert res == {"ok": True, "usage": {"month": "2026-12", "total": 1234, "limit": 10000}}
    assert called == []
    assert env["store"].get_total("user-a", "2026-12") == 1234   # 加算しない


def test_get_usage_action_for_new_user_is_zero(env, monkeypatch):
    assert main.invoke({"action": "get_usage"}, ctx("user-new"))["usage"]["total"] == 0


def test_get_usage_action_fail_closed(env, monkeypatch):
    def broken(sub, month):
        raise QuotaUnavailable()

    monkeypatch.setattr(env["store"], "get_total", broken)
    assert main.invoke({"action": "get_usage"}, ctx()) == {"ok": False, "error": "quota_unavailable"}
