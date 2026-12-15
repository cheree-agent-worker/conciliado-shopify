"""Lambda handlers with API Gateway REST proxy events."""

import base64
import json

import pytest

from conciliado import handlers
from conciliado.pey import PeyApiError

from .conftest import ORDER_GID, qr_paid_payload, signed
from .test_shopify import CLAIMS, _jwt


@pytest.fixture
def h(deps):
    handlers._deps = deps
    yield deps
    handlers._deps = None


def api_event(method, resource, body=None, headers=None, path_params=None):
    return {
        "httpMethod": method, "resource": resource, "headers": headers or {},
        "pathParameters": path_params, "body": json.dumps(body) if body is not None else None,
        "isBase64Encoded": False,
        "requestContext": {"domainName": "abc.execute-api.us-east-1.amazonaws.com", "stage": "prod"},
    }


def session_token(deps):
    claims = dict(CLAIMS, aud="test-client-id", dest="cafe-de-prueba.myshopify.com", exp=deps.now() + 60, nbf=deps.now() - 5)
    return _jwt(claims, secret="test-client-secret")


def test_extension_flow_charge_then_status_then_webhook(h):
    res = handlers.api_handler(api_event(
        "POST", "/charges", {"orderId": "gid://shopify/OrderIdentity/5551234"},
        {"Authorization": f"Bearer {session_token(h)}"},
    ), None)
    assert res["statusCode"] == 200
    assert res["headers"]["Access-Control-Allow-Origin"] == "*"
    view = json.loads(res["body"])
    assert view["status"] == "PENDING" and view["qrString"]
    assert view["payUrl"] == "https://abc.execute-api.us-east-1.amazonaws.com/prod/pay"

    status = lambda: json.loads(handlers.api_handler(
        api_event("GET", "/status/{token}", path_params={"token": view["statusToken"]}), None)["body"])
    assert status()["status"] == "PENDING"

    charge = h.store.charges_for_order(ORDER_GID)[0]
    body, hdrs = signed(qr_paid_payload(charge))
    event = {"httpMethod": "POST", "resource": "/webhooks/pey", "headers": hdrs,
             "body": base64.b64encode(body.encode()).decode(), "isBase64Encoded": True}
    wh = handlers.webhook_handler(event, None)
    assert wh["statusCode"] == 200
    assert status()["status"] == "PAID"


def test_bad_session_token_is_401(h):
    res = handlers.api_handler(api_event("POST", "/charges", {"orderId": "5551234"}, {"authorization": "Bearer x.y.z"}), None)
    assert res["statusCode"] == 401


def test_hosted_page_lookup_and_errors(h):
    ok = handlers.api_handler(api_event("POST", "/charges", {"orderNumber": "1042", "email": "compradora@example.com"}), None)
    assert ok["statusCode"] == 200
    bad = handlers.api_handler(api_event("POST", "/charges", {"orderNumber": "1042", "email": "x@example.com"}), None)
    assert bad["statusCode"] == 404
    assert json.loads(bad["body"])["message"].startswith("No encontramos")


def test_pey_error_maps_to_502_without_leaking_details(h):
    def boom(**kw):
        raise PeyApiError("API key does not have CoDi enabled", 400, "INVALID_STATE", "r1")
    h.pey.create_qr = boom
    res = handlers.api_handler(api_event("POST", "/charges", {"orderNumber": "1042", "email": "compradora@example.com"}), None)
    assert res["statusCode"] == 502
    assert "CoDi enabled" not in res["body"]


def test_pay_page_options_and_unknown_routes(h):
    page = handlers.api_handler(api_event("GET", "/pay"), None)
    assert page["statusCode"] == 200 and "Pagar mi pedido" in page["body"]
    assert handlers.api_handler(api_event("OPTIONS", "/charges"), None)["statusCode"] == 204
    assert handlers.api_handler(api_event("GET", "/nope"), None)["statusCode"] == 404


def test_webhook_handler_rejects_unsigned(h):
    res = handlers.webhook_handler({"headers": {}, "body": "{}", "isBase64Encoded": False}, None)
    assert res["statusCode"] == 401


def test_webhook_handler_returns_500_on_infrastructure_error_so_pey_retries(h):
    from botocore.exceptions import ClientError

    def ddb_down(webhook_id):
        raise ClientError({"Error": {"Code": "InternalServerError", "Message": "x"}}, "GetItem")

    h.store.event_seen = ddb_down
    body, hdrs = signed({"type": "codi.qr.payment_received", "transactionId": "t", "amount": 1})
    res = handlers.webhook_handler({"headers": hdrs, "body": body}, None)
    assert res["statusCode"] == 500


def test_webhook_handler_answers_200_to_a_signed_malformed_payload(h):
    body, hdrs = signed({"type": "codi.qr.payment_received", "transactionId": "t", "amount": "bad"})
    res = handlers.webhook_handler({"headers": hdrs, "body": body}, None)
    assert res["statusCode"] == 200
    assert json.loads(res["body"]) == {"outcome": "REVIEW", "reason": "MALFORMED"}


def test_secrets_are_reloaded_after_ttl(aws, monkeypatch):
    from conciliado.config import Secrets, Settings

    base = dict(pey_webhook_secret="w", pey_bank_account_id="b", shopify_client_id="c",
                shopify_client_secret="s", status_token_secret="t")
    loads = []

    def fake_load(secret_id, client=None):
        loads.append(secret_id)
        return Secrets(pey_api_key=f"key-{len(loads) if len(loads) < 3 else 2}", **base)

    clock = [1000.0]
    monkeypatch.setattr(handlers.Settings, "from_env", staticmethod(lambda: Settings(
        charges_table="charges", payments_table="payments", events_table="events",
        secret_id="sid", shopify_shop="cafe-de-prueba")))
    monkeypatch.setattr(handlers.Secrets, "load", staticmethod(fake_load))
    monkeypatch.setattr(handlers.time, "time", lambda: clock[0])
    monkeypatch.setattr(handlers, "_deps", None)
    monkeypatch.setattr(handlers, "_secrets_loaded_at", 0.0)

    first = handlers.get_deps()
    clock[0] += 299
    assert handlers.get_deps() is first and len(loads) == 1  # cached inside the TTL
    clock[0] += 2
    second = handlers.get_deps()  # TTL passed and the key rotated: rebuilt
    assert len(loads) == 2 and second is not first and second.secrets.pey_api_key == "key-2"
    clock[0] += 301
    assert handlers.get_deps() is second and len(loads) == 3  # re-read, unchanged: kept


def test_extension_rejects_old_orders_with_pay_page_hint(h):
    h.clock.t += 2 * 3600
    res = handlers.api_handler(api_event(
        "POST", "/charges", {"orderId": "5551234"}, {"Authorization": f"Bearer {session_token(h)}"},
    ), None)
    assert res["statusCode"] == 409
    assert json.loads(res["body"])["code"] == "USE_PAY_PAGE"
    assert h.pey.qr_calls == []


def test_auto_cancel_is_off_by_default():
    from conciliado.config import Settings

    env = {"CHARGES_TABLE": "c", "PAYMENTS_TABLE": "p", "EVENTS_TABLE": "e", "SECRET_ID": "s", "SHOPIFY_SHOP": "x"}
    s = Settings.from_env(env)
    assert s.cancel_after_minutes == 0 and s.extension_order_max_age_minutes == 60


def test_bank_account_id_is_optional_in_secrets():
    from conciliado.config import Secrets

    base = {"PEY_API_KEY": "k", "PEY_WEBHOOK_SECRET": "w", "SHOPIFY_CLIENT_ID": "c",
            "SHOPIFY_CLIENT_SECRET": "s", "STATUS_TOKEN_SECRET": "t"}

    class FakeSM:
        def __init__(self, data):
            self.data = data

        def get_secret_value(self, SecretId):
            return {"SecretString": json.dumps(self.data)}

    for value in (None, "", "REPLACE_ME"):
        data = dict(base) if value is None else {**base, "PEY_BANK_ACCOUNT_ID": value}
        assert Secrets.load("arn", client=FakeSM(data)).pey_bank_account_id is None
    assert Secrets.load("arn", client=FakeSM({**base, "PEY_BANK_ACCOUNT_ID": "01ABC"})).pey_bank_account_id == "01ABC"
