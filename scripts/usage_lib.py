"""使用量テーブルの読み書き (動作確認用スクリプト共通)。"""
import sys

import boto3
from common import REGION, stack_outputs, user_sub

sys.path.insert(0, "agent")
from quota import month_key  # noqa: E402


def table():
    name = stack_outputs("RlAgent")["UsageTableName"]
    return boto3.resource("dynamodb", region_name=REGION).Table(name)


def set_usage(user: str, total: int, month: str | None = None) -> None:
    """totalTokens を指定値にし、送信済みアラートを消す (入出力の内訳は 0 にする)。"""
    table().put_item(Item={"sub": user_sub(user), "month": month or month_key(),
                           "inputTokens": 0, "outputTokens": 0, "totalTokens": total})


def get_usage(user: str, month: str | None = None) -> dict:
    item = table().get_item(Key={"sub": user_sub(user), "month": month or month_key()}, ConsistentRead=True).get("Item")
    return item or {}


def delete_usage(user: str, month: str | None = None) -> None:
    table().delete_item(Key={"sub": user_sub(user), "month": month or month_key()})
