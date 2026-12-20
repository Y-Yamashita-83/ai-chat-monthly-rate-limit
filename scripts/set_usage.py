"""ユーザーの月間使用量を書き換える (動作確認用)。送信済みアラートの記録も消える。

使い方:
  uv run python scripts/set_usage.py A 7990               # A の今月の使用量を 7,990 にする
  uv run python scripts/set_usage.py A 100 --month 2026-11 # 先月分を作る (月替わりの再現用)
  uv run python scripts/set_usage.py B --delete            # B の今月のレコードを削除する (0 に戻す)
"""
import argparse

from usage_lib import delete_usage, get_usage, set_usage

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("user", choices=["A", "B"])
    p.add_argument("total", type=int, nargs="?")
    p.add_argument("--month")
    p.add_argument("--delete", action="store_true")
    a = p.parse_args()
    if a.delete:
        delete_usage(a.user, a.month)
    elif a.total is None:
        p.error("total か --delete を指定してください")
    else:
        set_usage(a.user, a.total, a.month)
    item = get_usage(a.user, a.month)
    print(f"{a.user}: total={int(item.get('totalTokens', 0)):,} alerted={sorted(item.get('alerted', []))}")
