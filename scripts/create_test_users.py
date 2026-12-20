"""Cognito にテストユーザー A / B を作成する (招待メールなし、パスワードは自動生成して .env.test に保存)。"""
import boto3
from botocore.exceptions import ClientError
from common import REGION, USERS, gen_password, read_env, stack_outputs, write_env


def main() -> None:
    pool = stack_outputs("RlAuth")["UserPoolId"]
    idp = boto3.client("cognito-idp", region_name=REGION)
    env = read_env()
    for key, email in USERS.items():
        pw_key = f"USER_{key}_PASSWORD"
        env.setdefault(pw_key, gen_password())
        try:
            idp.admin_create_user(
                UserPoolId=pool, Username=email, MessageAction="SUPPRESS",
                UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "UsernameExistsException":
                raise
        idp.admin_set_user_password(UserPoolId=pool, Username=email, Password=env[pw_key], Permanent=True)
        env[f"USER_{key}_EMAIL"] = email
        print(f"ready: {email}")
    write_env(env)
    print("passwords saved to .env.test (gitignored)")


if __name__ == "__main__":
    main()
