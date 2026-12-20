from datetime import datetime, timezone

import pytest
from botocore.exceptions import ClientError
from quota import QuotaUnavailable, UsageStore, crossed_thresholds, month_key


def test_month_key_switches_at_jst_midnight():
    assert month_key(datetime(2026, 12, 31, 14, 59, tzinfo=timezone.utc)) == "2026-12"
    assert month_key(datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)) == "2027-01"


@pytest.mark.parametrize("before,after,expected", [
    (7900, 8100, [80]),
    (9950, 10050, [100]),
    (7900, 10100, [80, 100]),
    (8100, 8200, []),
    (0, 7999, []),
    (7999, 8000, [80]),
])
def test_crossed_thresholds(before, after, expected):
    assert crossed_thresholds(before, after, 10000) == expected


class FakeTable:
    """UsageStore が使う get_item / update_item の最小限の動作を再現する。"""

    def __init__(self):
        self.items = {}

    def get_item(self, Key, ConsistentRead):
        item = self.items.get((Key["sub"], Key["month"]))
        return {"Item": item} if item else {}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues, ReturnValues=None, ConditionExpression=None):
        item = self.items.setdefault((Key["sub"], Key["month"]), {})
        v = ExpressionAttributeValues
        if "alerted" in UpdateExpression:
            if v[":n"] in item.get("alerted", set()):
                raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
            item.setdefault("alerted", set()).update(v[":s"])
            return {}
        for attr, ph in (("inputTokens", ":i"), ("outputTokens", ":o"), ("totalTokens", ":t")):
            item[attr] = item.get(attr, 0) + v[ph]
        return {"Attributes": {"totalTokens": item["totalTokens"]}}


def test_store_add_and_get():
    s = UsageStore(FakeTable())
    assert s.get_total("u1", "2026-12") == 0
    assert s.add("u1", "2026-12", {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15}) == 15
    assert s.add("u1", "2026-12", {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2}) == 17
    assert s.get_total("u1", "2026-12") == 17
    assert s.get_total("u2", "2026-12") == 0  # ユーザーごとに独立
    assert s.get_total("u1", "2027-01") == 0  # 月ごとに独立


def test_mark_alerted_only_once():
    s = UsageStore(FakeTable())
    assert s.mark_alerted("u1", "2026-12", 80) is True
    assert s.mark_alerted("u1", "2026-12", 80) is False
    assert s.mark_alerted("u1", "2026-12", 100) is True


def test_get_total_raises_quota_unavailable():
    class Broken:
        def get_item(self, **kw):
            raise ClientError({"Error": {"Code": "InternalServerError"}}, "GetItem")

    with pytest.raises(QuotaUnavailable):
        UsageStore(Broken()).get_total("u1", "2026-12")
