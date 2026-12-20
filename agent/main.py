"""AgentCore Runtime で動く Strands エージェント。

Runtime の JWT 認証で検証済みのトークンから sub を取り出し、
ユーザーごとの月間トークン使用量を DynamoDB で確認・加算する。
LLM (Bedrock) は Runtime から直接呼び出す。
"""
import functools
import logging
import os

import boto3
from alert import send_alert
from auth import MissingTokenError, extract_bearer, sub_from_token
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from quota import QuotaUnavailable, UsageStore, crossed_thresholds, month_key
from strands import Agent
from strands.models.bedrock import BedrockModel
from strands.types.exceptions import MaxTokensReachedException

logger = logging.getLogger("agent")
logging.basicConfig(level=logging.INFO)

app = BedrockAgentCoreApp()

SYSTEM_PROMPT = "簡潔に日本語で答えてください。"
TRUNCATED_NOTE = "\n\n(max_tokens に達したため途中で打ち切られました)"


def region() -> str:
    return os.environ.get("AWS_REGION", "ap-northeast-1")


def limit() -> int:
    return int(os.environ.get("MONTHLY_TOKEN_LIMIT", "10000"))


@functools.cache
def clients() -> dict:
    """AWS クライアントを 1 回だけ作る (テストでは monkeypatch で差し替える)。"""
    return {
        "store": UsageStore(boto3.resource("dynamodb", region_name=region()).Table(os.environ["USAGE_TABLE"])),
        "sns": boto3.client("sns", region_name=region()),
        "cognito": boto3.client("cognito-idp", region_name=region()),
    }


def build_agent() -> Agent:
    model = BedrockModel(
        model_id=os.environ.get("MODEL_ID", "jp.anthropic.claude-haiku-4-5-20251001-v1:0"),
        region_name=region(),
        max_tokens=int(os.environ.get("MAX_TOKENS", "1000")),
    )
    return Agent(model=model, system_prompt=SYSTEM_PROMPT, callback_handler=None)


def partial_text(agent) -> str:
    """agent.messages の末尾にある assistant メッセージの本文を返す。"""
    for m in reversed(agent.messages):
        if m.get("role") == "assistant":
            return "".join(b.get("text", "") for b in m.get("content", []))
    return ""


def consumed_usage(agent) -> dict:
    metrics = getattr(agent, "event_loop_metrics", None)
    return dict(getattr(metrics, "accumulated_usage", None) or {})


def record_usage(c: dict, sub: str, month: str, before: int, usage: dict) -> int:
    """使用量を加算し、しきい値を初めて超えたらアラートを送る。加算後の合計を返す。"""
    total = int(usage.get("totalTokens", 0))
    if total <= 0:
        return before
    try:
        after = c["store"].add(sub, month, usage)
    except Exception:  # noqa: BLE001 トークンは消費済みのため、回答は返してログに残す
        logger.exception("usage add failed sub=%s month=%s tokens=%s", sub, month, total)
        return before + total

    for percent in crossed_thresholds(before, after, limit()):
        try:
            if c["store"].mark_alerted(sub, month, percent):
                send_alert(sns=c["sns"], cognito=c["cognito"], topic_arn=os.environ["ALERT_TOPIC_ARN"],
                           user_pool_id=os.environ["USER_POOL_ID"], sub=sub, month=month,
                           total=after, limit=limit(), percent=percent)
                logger.info("alert sent sub=%s month=%s percent=%s total=%s", sub, month, percent, after)
        except Exception:  # noqa: BLE001 アラートの失敗でチャットは止めない
            logger.exception("alert failed sub=%s percent=%s", sub, percent)
    return after


@app.entrypoint
def invoke(payload: dict, context) -> dict:
    try:
        token = extract_bearer(getattr(context, "request_headers", None))
    except MissingTokenError:
        return {"ok": False, "error": "unauthorized"}

    sub = sub_from_token(token)  # Runtime の JWT 認証で検証済み
    month = month_key()
    c = clients()

    def usage(total: int) -> dict:
        return {"month": month, "total": total, "limit": limit()}

    try:
        before = c["store"].get_total(sub, month)
    except QuotaUnavailable:
        logger.exception("usage get failed sub=%s", sub)
        return {"ok": False, "error": "quota_unavailable"}  # fail-closed

    # 使用量の取得のみ (ログイン時の表示用)。LLM は呼ばない
    if payload.get("action") == "get_usage":
        return {"ok": True, "usage": usage(before)}

    if before >= limit():
        logger.info("sub=%s result=quota_exceeded total=%s", sub, before)
        return {"ok": False, "error": "quota_exceeded", "usage": usage(before)}

    agent = build_agent()
    truncated = False
    error = None
    try:
        text = str(agent(payload["prompt"]))
    except MaxTokensReachedException:
        text, truncated = partial_text(agent) + TRUNCATED_NOTE, True
    except Exception as e:  # noqa: BLE001
        logger.exception("model call failed sub=%s", sub)
        error = type(e).__name__

    # 失敗時を含め、消費したトークンは数える
    after = record_usage(c, sub, month, before, consumed_usage(agent))
    logger.info("sub=%s result=%s total=%s", sub, error or "ok", after)

    if error:
        return {"ok": False, "error": "internal", "message": error}
    return {"ok": True, "text": text, "truncated": truncated, "usage": usage(after)}


if __name__ == "__main__":
    app.run()
