import os

from aws_cdk import CfnOutput, Duration, Stack
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_elasticloadbalancingv2_actions as actions
from aws_cdk import aws_logs as logs
from aws_cdk import aws_route53 as route53
from aws_cdk import aws_route53_targets as targets
from constructs import Construct

STREAMLIT_PORT = 8501
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


class FrontendStack(Stack):
    def __init__(self, scope: Construct, id: str, *, vpc, auth, runtime_arn: str, domain_name: str,
                 fqdn: str, allowed_cidr: str, **kwargs):
        super().__init__(scope, id, **kwargs)

        zone = route53.HostedZone.from_lookup(self, "Zone", domain_name=domain_name)
        cert = acm.Certificate(self, "Cert", domain_name=fqdn, validation=acm.CertificateValidation.from_dns(zone))

        # ---- ALB (送信元 IP を SG で制限) ----
        alb_sg = ec2.SecurityGroup(self, "AlbSg", vpc=vpc, description="ALB: allowed source IP only",
                                   allow_all_outbound=False)
        for port in (80, 443):
            alb_sg.add_ingress_rule(ec2.Peer.ipv4(allowed_cidr), ec2.Port.tcp(port), f"allowed IP {port}")
        svc_sg = ec2.SecurityGroup(self, "ServiceSg", vpc=vpc, description="Streamlit task", allow_all_outbound=True)
        svc_sg.add_ingress_rule(alb_sg, ec2.Port.tcp(STREAMLIT_PORT), "from ALB")
        alb_sg.add_egress_rule(svc_sg, ec2.Port.tcp(STREAMLIT_PORT), "to tasks")
        # authenticate-cognito のため ALB から Cognito (HTTPS) へ出られるようにする
        alb_sg.add_egress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(443), "to Cognito")

        alb = elbv2.ApplicationLoadBalancer(self, "Alb", vpc=vpc, internet_facing=True, security_group=alb_sg,
                                            idle_timeout=Duration.seconds(300))

        # ---- ECS (Fargate) ----
        cluster = ecs.Cluster(self, "Cluster", vpc=vpc)
        task_def = ecs.FargateTaskDefinition(self, "TaskDef", cpu=512, memory_limit_mib=1024)
        task_def.add_container(
            "streamlit",
            image=ecs.ContainerImage.from_asset(os.path.join(ROOT, "frontend")),
            port_mappings=[ecs.PortMapping(container_port=STREAMLIT_PORT)],
            environment={"RUNTIME_ARN": runtime_arn, "AWS_REGION": self.region},
            logging=ecs.LogDrivers.aws_logs(stream_prefix="streamlit", log_retention=logs.RetentionDays.ONE_WEEK),
        )
        service = ecs.FargateService(self, "Service", cluster=cluster, task_definition=task_def, desired_count=1, circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=True),
                                     security_groups=[svc_sg],
                                     vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS))
        tg = elbv2.ApplicationTargetGroup(
            self, "Tg", vpc=vpc, port=STREAMLIT_PORT, protocol=elbv2.ApplicationProtocol.HTTP,
            targets=[service], health_check=elbv2.HealthCheck(path="/_stcore/health", healthy_http_codes="200",
                                                              interval=Duration.seconds(30)),
            deregistration_delay=Duration.seconds(10),
        )

        # ---- Listeners ----
        alb.add_listener("Http", port=80, open=False,
                         default_action=elbv2.ListenerAction.redirect(protocol="HTTPS", port="443", permanent=True))
        alb.add_listener(
            "Https", port=443, open=False, certificates=[cert],
            default_action=actions.AuthenticateCognitoAction(
                user_pool=auth.user_pool, user_pool_client=auth.alb_client, user_pool_domain=auth.domain,
                scope="openid", session_timeout=Duration.hours(1),
                next=elbv2.ListenerAction.forward([tg]),
            ),
        )

        route53.ARecord(self, "Record", zone=zone, record_name=fqdn,
                        target=route53.RecordTarget.from_alias(targets.LoadBalancerTarget(alb)))

        CfnOutput(self, "Url", value=f"https://{fqdn}/")
        CfnOutput(self, "Fqdn", value=fqdn)
        CfnOutput(self, "AllowedCidr", value=allowed_cidr)
        CfnOutput(self, "TargetGroupArn", value=tg.target_group_arn)
        CfnOutput(self, "AlbSecurityGroupId", value=alb_sg.security_group_id)
        CfnOutput(self, "ListenerNote", value="HTTPS listener uses authenticate-cognito -> forward")
