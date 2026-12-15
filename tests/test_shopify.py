"""Shopify adapter against a mocked HTTP transport."""

import base64
import hashlib
import hmac
import json
import urllib.parse

import pytest

from conciliado.shopify import (
    SessionTokenError,
    ShopifyAdmin,
    ShopifyError,
    order_gid_from_any,
    verify_session_token,
)


class FakeHttp:
    def __init__(self, graphql_responses):
        self.calls = []
        self.graphql_responses = list(graphql_responses)
        self.token_requests = 0

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        if url.endswith("/admin/oauth/access_token"):
            self.token_requests += 1
            return 200, json.dumps({"access_token": f"tok{self.token_requests}", "scope": "read_orders,write_orders", "expires_in": 86399}).encode()
        return self.graphql_responses.pop(0)


def gql(data):
    return 200, json.dumps({"data": data}).encode()


def admin(responses, clock=lambda: 1000.0):
    http = FakeHttp(responses)
    return ShopifyAdmin("cafe-de-prueba", "cid", "csecret", "2026-10", transport=http, clock=clock), http


def test_client_credentials_token_is_requested_once_and_cached():
    t = [1000.0]
    a, http = admin([gql({"orderMarkAsPaid": {"userErrors": []}})] * 3, clock=lambda: t[0])
    a.mark_paid("gid://shopify/Order/1")
    a.mark_paid("gid://shopify/Order/1")
    assert http.token_requests == 1
    method, url, headers, body = http.calls[0]
    assert url == "https://cafe-de-prueba.myshopify.com/admin/oauth/access_token"
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert urllib.parse.parse_qs(body.decode()) == {
        "grant_type": ["client_credentials"], "client_id": ["cid"], "client_secret": ["csecret"],
    }
    t[0] += 86399  # token expired -> refreshed
    a.mark_paid("gid://shopify/Order/1")
    assert http.token_requests == 2


def test_mark_paid_sends_order_mark_as_paid_with_order_gid():
    a, http = admin([gql({"orderMarkAsPaid": {"order": {"id": "x"}, "userErrors": []}})])
    a.mark_paid("gid://shopify/Order/42")
    _, url, headers, body = http.calls[-1]
    assert url == "https://cafe-de-prueba.myshopify.com/admin/api/2026-10/graphql.json"
    assert headers["X-Shopify-Access-Token"] == "tok1"
    sent = json.loads(body)
    assert "orderMarkAsPaid(input: $input)" in sent["query"]
    assert sent["variables"] == {"input": {"id": "gid://shopify/Order/42"}}


def test_user_errors_raise():
    a, _ = admin([gql({"orderMarkAsPaid": {"order": None, "userErrors": [{"field": ["id"], "message": "Order cannot be marked as paid"}]}})])
    with pytest.raises(ShopifyError, match="cannot be marked"):
        a.mark_paid("gid://shopify/Order/42")


def test_graphql_top_level_errors_and_http_errors_raise():
    a, _ = admin([(200, json.dumps({"errors": [{"message": "Throttled"}]}).encode()), (500, b"")])
    with pytest.raises(ShopifyError, match="Throttled"):
        a.get_order("gid://shopify/Order/1")
    with pytest.raises(ShopifyError, match="500"):
        a.get_order("gid://shopify/Order/1")


def test_tags_note_and_cancel_mutations():
    a, http = admin([
        gql({"tagsAdd": {"node": {"id": "x"}, "userErrors": []}}),
        gql({"orderUpdate": {"order": {"id": "x"}, "userErrors": []}}),
        gql({"orderCancel": {"job": {"id": "j"}, "orderCancelUserErrors": []}}),
        gql({"tagsRemove": {"node": {"id": "x"}, "userErrors": []}}),
    ])
    a.add_tags("gid://shopify/Order/1", ["codi-revisar"])
    a.set_note("gid://shopify/Order/1", "hola")
    a.cancel_order("gid://shopify/Order/1", "x" * 300)
    a.remove_tags("gid://shopify/Order/1", ["codi-revisar"])
    bodies = [json.loads(c[3]) for c in http.calls if "graphql" in c[1]]
    assert bodies[0]["variables"] == {"id": "gid://shopify/Order/1", "tags": ["codi-revisar"]}
    assert bodies[1]["variables"] == {"input": {"id": "gid://shopify/Order/1", "note": "hola"}}
    assert "restock: true" in bodies[2]["query"] and len(bodies[2]["variables"]["staffNote"]) == 255
    assert "tagsRemove(id: $id, tags: $tags)" in bodies[3]["query"]
    assert bodies[3]["variables"] == {"id": "gid://shopify/Order/1", "tags": ["codi-revisar"]}


def test_get_order_and_find_by_number():
    order = {"id": "gid://shopify/Order/1", "number": 1042, "name": "#1042"}
    a, http = admin([
        gql({"shop": {"name": "Café"}, "order": dict(order)}),
        gql({"shop": {"name": "Café"}, "orders": {"nodes": [dict(order, number=10420), dict(order)]}}),
        gql({"shop": {"name": "Café"}, "orders": {"nodes": []}}),
    ])
    assert a.get_order("gid://shopify/Order/1")["shopName"] == "Café"
    assert a.find_order_by_number(1042)["number"] == 1042
    assert json.loads(http.calls[-1][3])["variables"] == {"q": "name:1042"}
    assert a.find_order_by_number(7) is None


# --- session tokens -------------------------------------------------------


def _jwt(claims, secret="csecret", alg="HS256"):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    head, body = enc({"alg": alg, "typ": "JWT"}), enc(claims)
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{base64.urlsafe_b64encode(sig).decode().rstrip('=')}"


CLAIMS = {"dest": "cafe-de-prueba.myshopify.com", "aud": "cid", "exp": 2000, "nbf": 1000, "iat": 1000, "jti": "n"}


def test_session_token_valid():
    assert verify_session_token(_jwt(CLAIMS), "cid", "csecret", "cafe-de-prueba", now=1500)["aud"] == "cid"
    with_scheme = dict(CLAIMS, dest="https://cafe-de-prueba.myshopify.com")
    assert verify_session_token(_jwt(with_scheme), "cid", "csecret", "cafe-de-prueba", now=1500)


@pytest.mark.parametrize(
    "token, now",
    [
        (_jwt(CLAIMS, secret="wrong"), 1500),
        (_jwt(CLAIMS), 2011),  # expired (10 s leeway)
        (_jwt(CLAIMS), 989),  # not yet valid
        (_jwt(dict(CLAIMS, aud="other-app")), 1500),
        (_jwt(dict(CLAIMS, dest="otra-tienda.myshopify.com")), 1500),
        (_jwt(CLAIMS, alg="none"), 1500),
        ("not.a.jwt", 1500),
    ],
)
def test_session_token_rejected(token, now):
    with pytest.raises(SessionTokenError):
        verify_session_token(token, "cid", "csecret", "cafe-de-prueba", now=now)


def test_order_gid_normalization():
    assert order_gid_from_any("gid://shopify/OrderIdentity/123") == "gid://shopify/Order/123"
    assert order_gid_from_any("gid://shopify/Order/123") == "gid://shopify/Order/123"
    assert order_gid_from_any(123) == "gid://shopify/Order/123"
    assert order_gid_from_any("gid://shopify/Order/abc") is None
    assert order_gid_from_any(None) is None
