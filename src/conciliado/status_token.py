"""Unguessable, stateless status tokens: "<numeric order id>.<HMAC tag>".

The payer page can only read the status of an order it holds a token for, so
nobody can enumerate other buyers' orders by guessing ids.
"""

import base64
import hashlib
import hmac

ORDER_GID_PREFIX = "gid://shopify/Order/"


def _tag(secret: str, order_id: str) -> str:
    mac = hmac.new(secret.encode(), f"status:{order_id}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac[:18]).decode().rstrip("=")


def make(secret: str, order_gid: str) -> str:
    order_id = order_gid.removeprefix(ORDER_GID_PREFIX)
    return f"{order_id}.{_tag(secret, order_id)}"


def parse(secret: str, token: str) -> str | None:
    """Return the order GID for a valid token, else None."""
    order_id, _, tag = (token or "").partition(".")
    if not order_id.isdigit() or not tag:
        return None
    if not hmac.compare_digest(tag, _tag(secret, order_id)):
        return None
    return ORDER_GID_PREFIX + order_id
