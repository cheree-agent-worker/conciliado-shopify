"""Runtime configuration.

Non-secret settings come from Lambda environment variables (set by the CDK stack).
Secrets live in one AWS Secrets Manager secret (JSON) whose id is in SECRET_ID;
they are read at runtime, cached per container for at most 5 minutes (so a
rotation takes effect without a redeploy), and never logged or returned.
"""

import json
import os
from dataclasses import dataclass

import boto3

SECRET_KEYS = (
    "PEY_API_KEY",
    "PEY_WEBHOOK_SECRET",
    "SHOPIFY_CLIENT_ID",
    "SHOPIFY_CLIENT_SECRET",
    "STATUS_TOKEN_SECRET",
)


@dataclass(frozen=True)
class Settings:
    charges_table: str
    payments_table: str
    events_table: str
    secret_id: str
    shopify_shop: str  # store subdomain, e.g. "mi-tienda" for mi-tienda.myshopify.com
    shopify_api_version: str = "2026-10"
    payment_method_name: str = "CoDi"  # substring of the manual payment method name in Shopify
    push_enabled: bool = False
    qr_expiration_seconds: int = 600
    push_expiration_seconds: int = 600
    cancel_after_minutes: int = 0  # >0 auto-cancels (with restock) unpaid orders; off by default
    order_max_age_days: int = 7
    extension_order_max_age_minutes: int = 60  # thank-you page only charges recent orders
    pey_base_url: str = "https://api.pey.mx"

    @staticmethod
    def from_env(env=os.environ) -> "Settings":
        return Settings(
            charges_table=env["CHARGES_TABLE"],
            payments_table=env["PAYMENTS_TABLE"],
            events_table=env["EVENTS_TABLE"],
            secret_id=env["SECRET_ID"],
            shopify_shop=env["SHOPIFY_SHOP"],
            shopify_api_version=env.get("SHOPIFY_API_VERSION", "2026-10"),
            payment_method_name=env.get("PAYMENT_METHOD_NAME", "CoDi"),
            push_enabled=env.get("PUSH_ENABLED", "false").lower() == "true",
            qr_expiration_seconds=int(env.get("QR_EXPIRATION_SECONDS", "600")),
            push_expiration_seconds=int(env.get("PUSH_EXPIRATION_SECONDS", "600")),
            cancel_after_minutes=int(env.get("CANCEL_AFTER_MINUTES", "0")),
            order_max_age_days=int(env.get("ORDER_MAX_AGE_DAYS", "7")),
            extension_order_max_age_minutes=int(env.get("EXTENSION_ORDER_MAX_AGE_MINUTES", "60")),
            pey_base_url=env.get("PEY_BASE_URL", "https://api.pey.mx"),
        )


def _optional(value) -> str | None:
    """Empty or REPLACE_ME placeholder means "not set"."""
    if not value or str(value).startswith("REPLACE_ME"):
        return None
    return str(value)


@dataclass(frozen=True)
class Secrets:
    pey_api_key: str
    pey_webhook_secret: str
    # Optional: None = pey charges the CoDi account linked to the API key in the portal.
    pey_bank_account_id: str | None
    shopify_client_id: str
    shopify_client_secret: str
    status_token_secret: str

    def __repr__(self) -> str:  # never print secret values
        return "Secrets(<redacted>)"

    @staticmethod
    def load(secret_id: str, client=None) -> "Secrets":
        sm = client or boto3.client("secretsmanager")
        data = json.loads(sm.get_secret_value(SecretId=secret_id)["SecretString"])
        missing = [k for k in SECRET_KEYS if not data.get(k) or str(data[k]).startswith("REPLACE_ME")]
        if missing:
            raise RuntimeError(f"Secret {secret_id} is missing values for: {', '.join(missing)}")
        return Secrets(
            pey_api_key=data["PEY_API_KEY"],
            pey_webhook_secret=data["PEY_WEBHOOK_SECRET"],
            pey_bank_account_id=_optional(data.get("PEY_BANK_ACCOUNT_ID")),
            shopify_client_id=data["SHOPIFY_CLIENT_ID"],
            shopify_client_secret=data["SHOPIFY_CLIENT_SECRET"],
            status_token_secret=data["STATUS_TOKEN_SECRET"],
        )
