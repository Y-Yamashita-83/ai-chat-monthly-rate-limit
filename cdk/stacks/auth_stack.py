from aws_cdk import CfnOutput, RemovalPolicy, Stack
from aws_cdk import aws_cognito as cognito
from constructs import Construct


class AuthStack(Stack):
    """Cognito。ALB 用 (シークレットあり) と CLI 用 (シークレットなし) の 2 つの App Client を作る。"""

    def __init__(self, scope: Construct, id: str, *, fqdn: str, **kwargs):
        super().__init__(scope, id, **kwargs)

        self.user_pool = cognito.UserPool(
            self, "UserPool",
            user_pool_name="ai-chat-monthly-limit",
            self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True),
            password_policy=cognito.PasswordPolicy(min_length=12),
            removal_policy=RemovalPolicy.DESTROY,
        )
        self.domain = self.user_pool.add_domain(
            "Domain", cognito_domain=cognito.CognitoDomainOptions(domain_prefix=f"ai-chat-{self.account}")
        )

        # ALB の authenticate-cognito はクライアントシークレット付きの App Client が必要
        self.alb_client = self.user_pool.add_client(
            "AlbClient",
            generate_secret=True,
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=[cognito.OAuthScope.OPENID],
                callback_urls=[f"https://{fqdn}/oauth2/idpresponse"],
            ),
            supported_identity_providers=[cognito.UserPoolClientIdentityProvider.COGNITO],
        )
        # 結合テストと負荷試験のスクリプト用 (管理者認証フロー)
        self.cli_client = self.user_pool.add_client(
            "CliClient",
            generate_secret=False,
            auth_flows=cognito.AuthFlow(admin_user_password=True),
        )

        self.discovery_url = (
            f"https://cognito-idp.{self.region}.amazonaws.com/{self.user_pool.user_pool_id}"
            "/.well-known/openid-configuration"
        )
        self.allowed_clients = [self.alb_client.user_pool_client_id, self.cli_client.user_pool_client_id]

        CfnOutput(self, "UserPoolId", value=self.user_pool.user_pool_id)
        CfnOutput(self, "CliClientId", value=self.cli_client.user_pool_client_id)
