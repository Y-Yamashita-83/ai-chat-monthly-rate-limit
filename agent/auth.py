"""Authorization ヘッダーから Bearer トークンを取り出す。"""
import base64
import json


class MissingTokenError(Exception):
    """Authorization ヘッダーがない、または Bearer 形式でない。"""


def extract_bearer(request_headers: dict[str, str] | None) -> str:
    """ヘッダー名は大文字小文字を区別せず、JWT 文字列を返す。"""
    for key, value in (request_headers or {}).items():
        if key.lower() == "authorization" and value.lower().startswith("bearer "):
            token = value[7:].strip()
            if token:
                return token
    raise MissingTokenError()


def sub_from_token(token: str) -> str:
    """JWT の sub を署名検証なしで取り出す。取れなければ "unknown"。

    署名・有効期限・発行元・クライアントの検証は Runtime の JWT authorizer が実施済みのため、ここでは行わない。
    """
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return str(json.loads(base64.urlsafe_b64decode(payload)).get("sub", "unknown"))
    except Exception:
        return "unknown"
