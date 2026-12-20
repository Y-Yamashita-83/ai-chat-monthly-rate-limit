"""しきい値超過時に SNS でアラートを送る。"""
import logging

logger = logging.getLogger("agent.alert")


def lookup_email(cognito, user_pool_id: str, sub: str) -> str:
    """メールアドレスでサインインする User Pool では username が sub と同じ値になる。"""
    try:
        user = cognito.admin_get_user(UserPoolId=user_pool_id, Username=sub)
        return next((a["Value"] for a in user["UserAttributes"] if a["Name"] == "email"), "(取得できず)")
    except Exception:  # noqa: BLE001 アラートの本文用。取得できなくても送信は続ける
        logger.warning("email lookup failed sub=%s", sub)
        return "(取得できず)"


def build_message(*, email: str, sub: str, month: str, total: int, limit: int, percent: int) -> tuple[str, str]:
    subject = f"[トークン使用量] {percent}% 超過: {email}"
    lines = [
        f"ユーザー: {email} (sub={sub})",
        f"対象月: {month}",
        f"使用量: {total:,} / {limit:,} トークン ({percent}% 超過)",
    ]
    if percent >= 100:
        lines.append("今月の利用を停止しました。来月 1 日 0:00 (JST) に再開します。")
    return subject, "\n".join(lines)


def send_alert(*, sns, cognito, topic_arn: str, user_pool_id: str, sub: str, month: str,
               total: int, limit: int, percent: int) -> None:
    email = lookup_email(cognito, user_pool_id, sub)
    subject, body = build_message(email=email, sub=sub, month=month, total=total, limit=limit, percent=percent)
    sns.publish(TopicArn=topic_arn, Subject=subject, Message=body)
