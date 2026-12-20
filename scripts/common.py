"""スクリプト共通: スタック出力の取得、.env.test の読み書き、トークン取得。"""
import os
import secrets
import string

import boto3

REGION = "ap-northeast-1"
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENV_FILE = os.path.join(ROOT, ".env.test")
# テストユーザーのメールアドレス (招待メールは送らないため、実在しないアドレスでもよい)
USERS = {
    "A": os.environ.get("TEST_USER_A_EMAIL", "user-a@example.com"),
    "B": os.environ.get("TEST_USER_B_EMAIL", "user-b@example.com"),
}


def stack_outputs(*names: str) -> dict[str, str]:
    cfn = boto3.client("cloudformation", region_name=REGION)
    out: dict[str, str] = {}
    for n in names:
        for o in cfn.describe_stacks(StackName=n)["Stacks"][0].get("Outputs", []):
            out[o["OutputKey"]] = o["OutputValue"]
    return out


def read_env() -> dict[str, str]:
    if not os.path.exists(ENV_FILE):
        return {}
    return dict(l.strip().split("=", 1) for l in open(ENV_FILE) if "=" in l)


def write_env(d: dict[str, str]) -> None:
    fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.writelines(f"{k}={v}\n" for k, v in d.items())


def gen_password() -> str:
    chars = string.ascii_letters + string.digits
    core = "".join(secrets.choice(chars) for _ in range(16))
    return core + "aA1!"  # Cognito のポリシー (大小英字・数字・記号) を満たす


def get_token(user: str) -> str:
    """user は "A" か "B"。アクセストークンを返す。"""
    out = stack_outputs("RlAuth")
    env = read_env()
    idp = boto3.client("cognito-idp", region_name=REGION)
    res = idp.admin_initiate_auth(
        UserPoolId=out["UserPoolId"], ClientId=out["CliClientId"], AuthFlow="ADMIN_USER_PASSWORD_AUTH",
        AuthParameters={"USERNAME": USERS[user], "PASSWORD": env[f"USER_{user}_PASSWORD"]},
    )
    return res["AuthenticationResult"]["AccessToken"]


def user_sub(user: str) -> str:
    out = stack_outputs("RlAuth")
    idp = boto3.client("cognito-idp", region_name=REGION)
    u = idp.admin_get_user(UserPoolId=out["UserPoolId"], Username=USERS[user])
    return next(a["Value"] for a in u["UserAttributes"] if a["Name"] == "sub")
