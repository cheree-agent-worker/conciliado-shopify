"""Single-merchant stack: API Gateway REST + 3 Python 3.12 Lambdas + DynamoDB + Secrets Manager
+ an EventBridge schedule for reconciliation. No context lookups, so `cdk synth`
needs no AWS credentials.
"""

import json
import os

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigateway as apigw
from aws_cdk import aws_dynamodb as ddb
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as targets
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_secretsmanager as sm
from constructs import Construct

SRC_DIR = os.path.join(os.path.dirname(__file__), "..", "src")
SECRET_PLACEHOLDERS = [
    "PEY_API_KEY",
    "PEY_WEBHOOK_SECRET",
    "PEY_BANK_ACCOUNT_ID",
    "SHOPIFY_CLIENT_ID",
    "SHOPIFY_CLIENT_SECRET",
]


class ConciliadoStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        ctx = self.node.try_get_context
        shop = ctx("shop") or "REPLACE_ME_store_subdomain"

        # --- DynamoDB ----------------------------------------------------
        charges = ddb.Table(
            self, "Charges",
            partition_key=ddb.Attribute(name="charge_id", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(point_in_time_recovery_enabled=True),
            removal_policy=RemovalPolicy.RETAIN,
        )
        charges.add_global_secondary_index(
            index_name="by_order",
            partition_key=ddb.Attribute(name="order_gid", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="created_at", type=ddb.AttributeType.NUMBER),
            projection_type=ddb.ProjectionType.KEYS_ONLY,
        )
        charges.add_global_secondary_index(
            index_name="by_status",
            partition_key=ddb.Attribute(name="status", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="expires_at", type=ddb.AttributeType.NUMBER),
            projection_type=ddb.ProjectionType.KEYS_ONLY,
        )
        charges.add_global_secondary_index(
            index_name="by_pey_ref",
            partition_key=ddb.Attribute(name="pey_ref", type=ddb.AttributeType.STRING),
            projection_type=ddb.ProjectionType.KEYS_ONLY,
        )

        payments = ddb.Table(
            self, "Payments",
            partition_key=ddb.Attribute(name="transaction_id", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(point_in_time_recovery_enabled=True),
            removal_policy=RemovalPolicy.RETAIN,
        )
        payments.add_global_secondary_index(
            index_name="by_sync",
            partition_key=ddb.Attribute(name="sync_pending", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="received_at", type=ddb.AttributeType.NUMBER),
            projection_type=ddb.ProjectionType.KEYS_ONLY,
        )

        webhook_events = ddb.Table(
            self, "WebhookEvents",
            partition_key=ddb.Attribute(name="webhook_id", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="ttl",
            removal_policy=RemovalPolicy.DESTROY,
        )

        # --- Secrets (values are set after deploy, never in code) ---------
        secret = sm.Secret(
            self, "AppSecrets",
            description="Conciliado para Shopify: pey API key, webhook secret, bankAccountId, Shopify client id/secret.",
            generate_secret_string=sm.SecretStringGenerator(
                secret_string_template=json.dumps({k: "REPLACE_ME" for k in SECRET_PLACEHOLDERS}),
                generate_string_key="STATUS_TOKEN_SECRET",
                exclude_punctuation=True,
                password_length=48,
            ),
        )

        # --- Lambdas ------------------------------------------------------
        env = {
            "CHARGES_TABLE": charges.table_name,
            "PAYMENTS_TABLE": payments.table_name,
            "EVENTS_TABLE": webhook_events.table_name,
            "SECRET_ID": secret.secret_arn,
            "SHOPIFY_SHOP": shop,
            "SHOPIFY_API_VERSION": ctx("shopifyApiVersion") or "2026-10",
            "PAYMENT_METHOD_NAME": ctx("paymentMethodName") or "CoDi",
            "PUSH_ENABLED": str(ctx("pushEnabled") or "false").lower(),
            "QR_EXPIRATION_SECONDS": str(ctx("qrExpirationSeconds") or 600),
            "PUSH_EXPIRATION_SECONDS": str(ctx("pushExpirationSeconds") or 600),
            "CANCEL_AFTER_MINUTES": str(ctx("cancelAfterMinutes") if ctx("cancelAfterMinutes") is not None else 0),
            "ORDER_MAX_AGE_DAYS": str(ctx("orderMaxAgeDays") or 7),
            "EXTENSION_ORDER_MAX_AGE_MINUTES": str(ctx("extensionOrderMaxAgeMinutes") or 60),
        }
        code = lambda_.Code.from_asset(SRC_DIR, exclude=["**/__pycache__", "**/*.pyc"])

        def fn(name: str, handler: str, timeout: int) -> lambda_.Function:
            f = lambda_.Function(
                self, name,
                runtime=lambda_.Runtime.PYTHON_3_12,
                architecture=lambda_.Architecture.ARM_64,
                handler=handler,
                code=code,
                memory_size=256,
                timeout=Duration.seconds(timeout),
                environment=env,
                log_group=logs.LogGroup(
                    self, f"{name}Logs",
                    retention=logs.RetentionDays.ONE_MONTH,
                    removal_policy=RemovalPolicy.DESTROY,
                ),
            )
            secret.grant_read(f)
            return f

        api_fn = fn("ApiFn", "conciliado.handlers.api_handler", 20)
        webhook_fn = fn("WebhookFn", "conciliado.handlers.webhook_handler", 25)
        reconcile_fn = fn("ReconcileFn", "conciliado.handlers.reconcile_handler", 120)

        charges.grant_read_write_data(api_fn)
        for f in (webhook_fn, reconcile_fn):
            charges.grant_read_write_data(f)
            payments.grant_read_write_data(f)
        webhook_events.grant_read_write_data(webhook_fn)

        # --- API Gateway ----------------------------------------------------
        # Per-method throttles, so a flood of the public buyer routes cannot get pey's
        # webhooks answered 429. The webhook's authenticity is enforced by its signature;
        # POST /charges calls Shopify and pey, so it gets the tightest limit.
        def throttle(rate: int, burst: int) -> apigw.MethodDeploymentOptions:
            return apigw.MethodDeploymentOptions(throttling_rate_limit=rate, throttling_burst_limit=burst)

        api = apigw.RestApi(
            self, "Api",
            rest_api_name="conciliado-shopify",
            cloud_watch_role=False,
            deploy_options=apigw.StageOptions(
                stage_name="prod",
                throttling_rate_limit=20,
                throttling_burst_limit=40,
                method_options={
                    "/webhooks/pey/POST": throttle(100, 200),
                    "/charges/POST": throttle(3, 6),
                    "/status/{token}/GET": throttle(20, 40),
                    "/pay/GET": throttle(5, 10),
                },
            ),
        )
        cors = apigw.CorsOptions(
            allow_origins=apigw.Cors.ALL_ORIGINS,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
            max_age=Duration.hours(2),
        )
        api_integration = apigw.LambdaIntegration(api_fn)

        api.root.add_resource("charges", default_cors_preflight_options=cors).add_method("POST", api_integration)
        api.root.add_resource("status", default_cors_preflight_options=cors).add_resource("{token}").add_method(
            "GET", api_integration
        )
        api.root.add_resource("pay").add_method("GET", api_integration)
        api.root.add_resource("webhooks").add_resource("pey").add_method("POST", apigw.LambdaIntegration(webhook_fn))

        # --- Reconciliation schedule ----------------------------------------
        events.Rule(
            self, "ReconcileSchedule",
            schedule=events.Schedule.rate(Duration.minutes(5)),
            targets=[targets.LambdaFunction(reconcile_fn)],
        )

        CfnOutput(self, "ApiUrl", value=api.url)
        CfnOutput(self, "WebhookUrl", value=f"{api.url}webhooks/pey", description="Paste into portal.pey.mx > Desarrollador > Webhook")
        CfnOutput(self, "PayPageUrl", value=f"{api.url}pay", description="Hosted 'Pagar mi pedido' page")
        CfnOutput(self, "SecretArn", value=secret.secret_arn)
        CfnOutput(self, "ReconcileFunctionName", value=reconcile_fn.function_name)
