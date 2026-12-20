"""ALB (authenticate-cognito) が付与するヘッダーからユーザー情報を取り出す。"""
import base64
import json
from dataclasses import dataclass

ACCESS_TOKEN_HEADER = "x-amzn-oidc-accesstoken"
USER_CLAIMS_HEADER = "x-amzn-oidc-data"


class NotAuthenticated(Exception):
    pass


@dataclass(frozen=True)
class User:
    token: str          # Cognito のアクセストークン (Runtime に Bearer で渡す)
    sub: str
    email: str | None   # 表示用。取得できない場合は None


def _payload(jwt_str: str) -> dict:
    """JWT のペイロードを署名検証なしで取り出す。

    ALB の x-amzn-oidc-data は末尾にパディング (=) が付くため、いったん外して付け直す。
    """
    seg = jwt_str.split(".")[1].rstrip("=")
    return json.loads(base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)))


def _header(headers, name: str) -> str | None:
    return next((v for k, v in dict(headers).items() if k.lower() == name), None)


def get_user(headers) -> User:
    """表示用のユーザー情報を返す。

    署名検証はしない。アクセストークンは Runtime の JWT 認証が検証し、
    ALB の SG により ECS には ALB 経由でしか到達できないため。
    """
    token = _header(headers, ACCESS_TOKEN_HEADER)
    if not token:
        raise NotAuthenticated()
    try:
        sub = _payload(token)["sub"]
    except Exception as e:
        raise NotAuthenticated() from e

    email = None
    claims_jwt = _header(headers, USER_CLAIMS_HEADER)
    if claims_jwt:
        try:
            email = _payload(claims_jwt).get("email")
        except Exception:  # noqa: BLE001 表示用のため、取れなくても続ける
            email = None
    return User(token=token, sub=sub, email=email)
