"""Runtime を指定ユーザーのトークンで N 回呼び、結果と使用量を表形式で出力する。

使い方: uv run python scripts/trial.py A 5 [間隔秒]
"""
import sys
import time
from datetime import datetime

import httpx
from common import REGION, get_token, stack_outputs

sys.path.insert(0, "frontend")
from runtime_client import invoke_runtime, new_session_id  # noqa: E402


def main(user: str, n: int, interval: float) -> None:
    arn = stack_outputs("RlAgent")["RuntimeArn"]
    token = get_token(user)
    sid = new_session_id()
    print("time\tuser\tresult\tusage")
    for _ in range(n):
        try:
            r = invoke_runtime(region=REGION, runtime_arn=arn, token=token, session_id=sid, prompt="1+1は？数字だけ答えて")
            res = "ok" if r.get("ok") else r.get("error")
            u = r.get("usage") or {}
            print(f"{datetime.now():%H:%M:%S}\t{user}\t{res}\t{u.get('total', '-')}/{u.get('limit', '-')}")
        except httpx.HTTPError as e:
            print(f"{datetime.now():%H:%M:%S}\t{user}\thttp_error\t{e}")
        time.sleep(interval)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 0.5)
