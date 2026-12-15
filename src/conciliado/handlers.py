"""Lambda entry points (API Gateway REST proxy events + EventBridge schedule)."""

import base64
import json
import time
from pathlib import Path

from . import service
from .config import Secrets, Settings
from .pey import PeyApiError, PeyClient
from .service import ApiError, Deps, log
from .shopify import SessionTokenError, ShopifyAdmin, ShopifyError, verify_session_token
from .store import Store

_deps: Deps | None = None
_secrets_loaded_at = 0.0  # 0 means "not loaded by get_deps" (e.g. injected by tests)
SECRETS_TTL_SECONDS = 300
_PAY_PAGE = (Path(__file__).parent / "pay_page.html").read_text(encoding="utf-8")

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Authorization, Content-Type",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
}


def _build_deps(settings: Settings, secrets: Secrets) -> Deps:
    return Deps(
        settings=settings,
        secrets=secrets,
        store=Store(settings.charges_table, settings.payments_table, settings.events_table),
        pey=PeyClient(secrets.pey_api_key, settings.pey_base_url),
        shopify=ShopifyAdmin(
            settings.shopify_shop,
            secrets.shopify_client_id,
            secrets.shopify_client_secret,
            settings.shopify_api_version,
        ),
    )


def get_deps() -> Deps:
    """Build dependencies once per Lambda container. Secrets are re-read every
    SECRETS_TTL_SECONDS so a rotated pey key or webhook secret is picked up without
    a cold start; clients are rebuilt only when a value actually changed."""
    global _deps, _secrets_loaded_at
    now = time.time()
    if _deps is None or (_secrets_loaded_at and now - _secrets_loaded_at > SECRETS_TTL_SECONDS):
        settings = _deps.settings if _deps is not None else Settings.from_env()
        secrets = Secrets.load(settings.secret_id)
        if _deps is None or secrets != _deps.secrets:
            _deps = _build_deps(settings, secrets)
        _secrets_loaded_at = now
    return _deps


def _json(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", **CORS},
        "body": json.dumps(body, ensure_ascii=False),
    }


def _raw_body(event: dict) -> str:
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8")
    return body


def _header(event: dict, name: str) -> str | None:
    for k, v in (event.get("headers") or {}).items():
        if k.lower() == name:
            return v
    return None


def _pay_url(event: dict) -> str | None:
    rc = event.get("requestContext") or {}
    if rc.get("domainName") and rc.get("stage"):
        return f"https://{rc['domainName']}/{rc['stage']}/pay"
    return None


def _post_charges(deps: Deps, event: dict) -> dict:
    try:
        body = json.loads(_raw_body(event) or "{}")
        if not isinstance(body, dict):
            raise ValueError
    except ValueError:
        raise ApiError(400, "INVALID_JSON", "Solicitud no válida.")
    auth = _header(event, "authorization") or ""
    if auth.startswith("Bearer "):
        # Checkout UI extension (thank-you page): Shopify session token.
        verify_session_token(
            auth[7:],
            deps.secrets.shopify_client_id,
            deps.secrets.shopify_client_secret,
            deps.settings.shopify_shop,
            now=deps.clock(),
        )
        order = service.order_for_extension(deps, body.get("orderId"))
    else:
        # Hosted "Pagar mi pedido" page: order number + email.
        order = service.find_order_for_buyer(deps, body.get("orderNumber"), body.get("email") or "")
    view = service.create_charge(deps, order, body.get("method") or "qr", body.get("phone"))
    view["payUrl"] = _pay_url(event)
    return view


def api_handler(event, context):
    method = event.get("httpMethod")
    resource = event.get("resource")
    try:
        if method == "OPTIONS":
            return {"statusCode": 204, "headers": CORS, "body": ""}
        if resource == "/pay" and method == "GET":
            return {
                "statusCode": 200,
                "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"},
                "body": _PAY_PAGE,
            }
        deps = get_deps()
        if resource == "/charges" and method == "POST":
            return _json(200, _post_charges(deps, event))
        if resource == "/status/{token}" and method == "GET":
            token = (event.get("pathParameters") or {}).get("token") or ""
            return _json(200, service.status_for_token(deps, token))
        return _json(404, {"code": "NOT_FOUND", "message": "Ruta no encontrada."})
    except ApiError as e:
        return _json(e.status, {"code": e.code, "message": e.message})
    except SessionTokenError as e:
        log("session_token_rejected", reason=str(e))
        return _json(401, {"code": "UNAUTHORIZED", "message": "Sesión no válida."})
    except PeyApiError as e:
        log("pey_error", status=e.status, type=e.error_type, request_id=e.request_id, message=str(e))
        return _json(502, {"code": "PEY_ERROR", "message": "No pudimos generar el cobro CoDi. Intenta de nuevo en un momento."})
    except ShopifyError as e:
        log("shopify_error", message=str(e))
        return _json(502, {"code": "SHOPIFY_ERROR", "message": "No pudimos consultar tu pedido. Intenta de nuevo en un momento."})
    except Exception as e:
        log("unhandled_error", error=repr(e))
        return _json(500, {"code": "INTERNAL", "message": "Ocurrió un error. Intenta de nuevo."})


def webhook_handler(event, context):
    """POST /webhooks/pey. 401 for a bad signature. A verified payload, even a malformed
    one, is recorded (PAID or REVIEW) and answered 200. 500 is reserved for
    infrastructure failures (DynamoDB, Secrets Manager) so pey retries those."""
    try:
        status, body = service.handle_webhook(get_deps(), _raw_body(event), event.get("headers") or {})
    except Exception as e:
        log("webhook_error", error=repr(e))
        status, body = 500, {"error": "processing failed"}
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def reconcile_handler(event, context):
    return service.reconcile(get_deps())
