"""ユーザー A / B の月間使用量を表示する。使い方: uv run python scripts/show_usage.py [--month 2026-12]"""
import argparse

from common import USERS, stack_outputs
from usage_lib import get_usage

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--month")
    a = p.parse_args()
    limit = int(stack_outputs("RlAgent")["MonthlyTokenLimit"])
    for u, email in USERS.items():
        item = get_usage(u, a.month)
        total = int(item.get("totalTokens", 0))
        print(f"{u} {email}: month={item.get('month', a.month or '(今月)')} total={total:,}/{limit:,} "
              f"({total * 100 // limit}%) in={int(item.get('inputTokens', 0)):,} out={int(item.get('outputTokens', 0)):,} "
              f"alerted={sorted(int(x) for x in item.get('alerted', []))}")
