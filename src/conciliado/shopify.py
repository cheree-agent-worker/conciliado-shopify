"""Shopify adapter: session-token verification + Admin GraphQL calls.

Verified against shopify.dev (Admin GraphQL 2026-10):
- orderMarkAsPaid(input: {id}) -> {order, userErrors}. Needs write_orders and the
  mark_orders_as_paid permission. It takes no payment reference, so the pey
  transactionId is written to the order note and tags in follow-up calls.
- tagsAdd(id, tags) / tagsRemove(id, tags) -> {node, userErrors}
- orderUpdate(input: {id, note}) -> {order, userErrors}
- orderCancel(orderId, reason, restock, notifyCustomer, staffNote) -> {job, orderCancelUserErrors}
- Order fields: id name number note createdAt cancelledAt displayFinancialStatus
  paymentGatewayNames totalOutstandingSet currencyCode, plus email (protected
  customer data) only for the hosted-page lookup
Auth: Dev Dashboard app on a store in the same organization -> client credentials
grant (POST /admin/oauth/access_token, form-encoded, token valid 86399 s).
Session tokens from checkout UI extensions: HS256 JWT signed with the app client
secret, aud == client id, dest == shop domain (same checks as Shopify's
shopify-app-python verify_checkout_ui_ext_req, 10 s leeway).
"""

import base64
import hashlib
import hmac
import json
import time
import urllib.parse

from .http import Transport, urllib_transport

ORDER_GID_PREFIX = "gid://shopify/Order/"


class ShopifyError(Exception):
    pass


class SessionTokenError(Exception):
    pass


def order_gid_from_any(order_id) -> str | None:
    """Normalize an order id from the thank-you page (GID of any Order* type, or
    a numeric id) to an Admin API Order GID."""
    s = str(order_id or "").strip()
    tail = s.rsplit("/", 1)[-1]
    if not tail.isdigit():
        return None
    return ORDER_GID_PREFIX + tail


def _b64url_decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def verify_session_token(token: str, client_id: str, client_secret: str, shop: str, now: float | None = None) -> dict:
    """Verify a checkout UI extension session token. Returns its claims."""
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
        header = json.loads(_b64url_decode(header_b64))
        claims = json.loads(_b64url_decode(payload_b64))
        sig = _b64url_decode(sig_b64)
    except Exception as e:
        raise SessionTokenError("Malformed session token") from e
    if header.get("alg") != "HS256":
        raise SessionTokenError("Unexpected session token algorithm")
    expected = hmac.new(client_secret.encode(), f"{header_b64}.{payload_b64}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        raise SessionTokenError("Invalid session token signature")
    t = now if now is not None else time.time()
    leeway = 10
    if not isinstance(claims.get("exp"), (int, float)) or t > claims["exp"] + leeway:
        raise SessionTokenError("Session token expired")
    if isinstance(claims.get("nbf"), (int, float)) and t < claims["nbf"] - leeway:
        raise SessionTokenError("Session token not yet valid")
    if claims.get("aud") != client_id:
        raise SessionTokenError("Session token audience mismatch")
    dest = str(claims.get("dest") or "").replace("https://", "").removesuffix(".myshopify.com")
    if dest != shop:
        raise SessionTokenError("Session token is for another shop")
    return claims


# No protected customer data here (email/phone), so order reads and the webhook
# sync keep working even if that access is not approved for the app.
ORDER_FIELDS = """
  id name number note createdAt cancelledAt
  displayFinancialStatus paymentGatewayNames currencyCode
  totalOutstandingSet { shopMoney { amount currencyCode } }
"""


class ShopifyAdmin:
    def __init__(
        self,
        shop: str,
        client_id: str,
        client_secret: str,
        api_version: str = "2026-10",
        transport: Transport = urllib_transport,
        clock=time.time,
    ):
        self.shop = shop  # subdomain, without .myshopify.com
        self._client_id = client_id
        self._client_secret = client_secret
        self._api_version = api_version
        self._transport = transport
        self._clock = clock
        self._token: str | None = None
        self._token_expires = 0.0

    # --- auth -------------------------------------------------------------
    def _access_token(self) -> str:
        if self._token and self._clock() < self._token_expires - 60:
            return self._token
        body = urllib.parse.urlencode(
            {"grant_type": "client_credentials", "client_id": self._client_id, "client_secret": self._client_secret}
        ).encode()
        status, raw = self._transport(
            "POST",
            f"https://{self.shop}.myshopify.com/admin/oauth/access_token",
            {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            body,
        )
        if status != 200:
            raise ShopifyError(f"Shopify token request failed ({status})")
        data = json.loads(raw)
        self._token = data["access_token"]
        self._token_expires = self._clock() + float(data.get("expires_in", 3600))
        return self._token

    def graphql(self, query: str, variables: dict | None = None) -> dict:
        status, raw = self._transport(
            "POST",
            f"https://{self.shop}.myshopify.com/admin/api/{self._api_version}/graphql.json",
            {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-Shopify-Access-Token": self._access_token(),
            },
            json.dumps({"query": query, "variables": variables or {}}).encode(),
        )
        if status == 401:
            self._token = None  # force a fresh token next time
        if status != 200:
            raise ShopifyError(f"Shopify GraphQL HTTP {status}")
        payload = json.loads(raw)
        if payload.get("errors"):
            raise ShopifyError(f"Shopify GraphQL errors: {payload['errors']}")
        return payload["data"]

    @staticmethod
    def _check_user_errors(result: dict, key: str = "userErrors") -> None:
        errors = (result or {}).get(key) or []
        if errors:
            raise ShopifyError("; ".join(str(e.get("message")) for e in errors))

    # --- reads ------------------------------------------------------------
    def get_order(self, order_gid: str) -> dict | None:
        data = self.graphql(
            f"query Order($id: ID!) {{ shop {{ name }} order(id: $id) {{ {ORDER_FIELDS} }} }}",
            {"id": order_gid},
        )
        order = data.get("order")
        if order is not None:
            order["shopName"] = (data.get("shop") or {}).get("name")
        return order

    def find_order_by_number(self, number: int) -> dict | None:
        data = self.graphql(
            # email is protected customer data: only requested for the /pay lookup.
            f"query Find($q: String!) {{ shop {{ name }} orders(first: 5, query: $q) {{ nodes {{ {ORDER_FIELDS} email }} }} }}",
            {"q": f"name:{number}"},
        )
        for order in (data.get("orders") or {}).get("nodes") or []:
            if order.get("number") == number:
                order["shopName"] = (data.get("shop") or {}).get("name")
                return order
        return None

    # --- writes -----------------------------------------------------------
    def mark_paid(self, order_gid: str) -> None:
        data = self.graphql(
            "mutation MarkPaid($input: OrderMarkAsPaidInput!) {"
            " orderMarkAsPaid(input: $input) { order { id displayFinancialStatus } userErrors { field message } } }",
            {"input": {"id": order_gid}},
        )
        self._check_user_errors(data.get("orderMarkAsPaid"))

    def add_tags(self, order_gid: str, tags: list[str]) -> None:
        data = self.graphql(
            "mutation Tags($id: ID!, $tags: [String!]!) {"
            " tagsAdd(id: $id, tags: $tags) { node { id } userErrors { field message } } }",
            {"id": order_gid, "tags": tags},
        )
        self._check_user_errors(data.get("tagsAdd"))

    def remove_tags(self, order_gid: str, tags: list[str]) -> None:
        data = self.graphql(
            "mutation Untag($id: ID!, $tags: [String!]!) {"
            " tagsRemove(id: $id, tags: $tags) { node { id } userErrors { field message } } }",
            {"id": order_gid, "tags": tags},
        )
        self._check_user_errors(data.get("tagsRemove"))

    def set_note(self, order_gid: str, note: str) -> None:
        data = self.graphql(
            "mutation Note($input: OrderInput!) {"
            " orderUpdate(input: $input) { order { id } userErrors { field message } } }",
            {"input": {"id": order_gid, "note": note}},
        )
        self._check_user_errors(data.get("orderUpdate"))

    def cancel_order(self, order_gid: str, staff_note: str) -> None:
        data = self.graphql(
            "mutation Cancel($orderId: ID!, $staffNote: String) {"
            " orderCancel(orderId: $orderId, reason: OTHER, restock: true, notifyCustomer: false,"
            " staffNote: $staffNote) { job { id } orderCancelUserErrors { field message code } } }",
            {"orderId": order_gid, "staffNote": staff_note[:255]},
        )
        self._check_user_errors(data.get("orderCancel"), "orderCancelUserErrors")
