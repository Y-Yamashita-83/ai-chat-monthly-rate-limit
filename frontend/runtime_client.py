"""AgentCore Runtime の InvokeAgentRuntime を Bearer 認証の HTTPS で呼び出す。"""
import uuid
from urllib.parse import quote

import httpx


def new_session_id() -> str:
    """33 文字以上の ID を返す (uuid4 の hex は 32 文字のため 2 つ連結する)。"""
    return uuid.uuid4().hex + uuid.uuid4().hex[:8]


def build_url(region: str, runtime_arn: str) -> str:
    return (
        f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/"
        f"{quote(runtime_arn, safe='')}/invocations?qualifier=DEFAULT"
    )


def _post(*, region: str, runtime_arn: str, token: str, session_id: str, payload: dict, timeout: float) -> dict:
    r = httpx.post(
        build_url(region, runtime_arn),
        json=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session_id,
        },
        timeout=timeout,
    )
    r.raise_for_status()
    return r.json()


def invoke_runtime(*, region: str, runtime_arn: str, token: str, session_id: str, prompt: str, timeout: float = 60.0) -> dict:
    return _post(region=region, runtime_arn=runtime_arn, token=token, session_id=session_id,
                 payload={"prompt": prompt}, timeout=timeout)


def get_usage(*, region: str, runtime_arn: str, token: str, session_id: str, timeout: float = 30.0) -> dict:
    """今月の使用量だけを取得する (LLM は呼ばない)。"""
    return _post(region=region, runtime_arn=runtime_arn, token=token, session_id=session_id,
                 payload={"action": "get_usage"}, timeout=timeout)
