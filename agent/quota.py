"""ユーザー (JWT の sub) ごとの月間トークン使用量を DynamoDB で管理する。"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from botocore.exceptions import BotoCoreError, ClientError

JST = ZoneInfo("Asia/Tokyo")
ALERT_PERCENTS = (80, 100)


def month_key(now: datetime | None = None) -> str:
    """日本時間の年月 (例: "2026-12")。毎月 1 日 0:00 JST で切り替わる。"""
    return (now or datetime.now(timezone.utc)).astimezone(JST).strftime("%Y-%m")


def crossed_thresholds(before: int, after: int, limit: int, percents=ALERT_PERCENTS) -> list[int]:
    """今回の加算で新たに到達したしきい値 (%) を返す。"""
    return [p for p in percents if before < limit * p / 100 <= after]


class QuotaUnavailable(Exception):
    """DynamoDB にアクセスできない。fail-closed のため推論を止める。"""


class UsageStore:
    def __init__(self, table):
        """table は boto3 の DynamoDB Table リソース。"""
        self.table = table

    @staticmethod
    def _key(sub: str, month: str) -> dict:
        return {"sub": sub, "month": month}

    def get_total(self, sub: str, month: str) -> int:
        try:
            item = self.table.get_item(Key=self._key(sub, month), ConsistentRead=True).get("Item")
        except (ClientError, BotoCoreError) as e:
            raise QuotaUnavailable() from e
        return int(item.get("totalTokens", 0)) if item else 0

    def add(self, sub: str, month: str, usage: dict) -> int:
        """使用量を ADD で加算し、加算後の totalTokens を返す。"""
        res = self.table.update_item(
            Key=self._key(sub, month),
            UpdateExpression="ADD inputTokens :i, outputTokens :o, totalTokens :t SET updatedAt = :u",
            ExpressionAttributeValues={
                ":i": int(usage.get("inputTokens", 0)),
                ":o": int(usage.get("outputTokens", 0)),
                ":t": int(usage.get("totalTokens", 0)),
                ":u": datetime.now(timezone.utc).isoformat(),
            },
            ReturnValues="UPDATED_NEW",
        )
        return int(res["Attributes"]["totalTokens"])

    def mark_alerted(self, sub: str, month: str, percent: int) -> bool:
        """送信済みしきい値に percent を追加する。すでに送信済みなら False。"""
        try:
            self.table.update_item(
                Key=self._key(sub, month),
                UpdateExpression="ADD alerted :s",
                ConditionExpression="attribute_not_exists(alerted) OR NOT contains(alerted, :n)",
                ExpressionAttributeValues={":s": {percent}, ":n": percent},
            )
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise
