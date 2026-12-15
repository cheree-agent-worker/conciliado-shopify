"""Standard Webhooks verification (https://www.standardwebhooks.com/), as used by pey.

Signed content is f"{webhook-id}.{webhook-timestamp}.{raw body}", HMAC-SHA256
with the base64-decoded secret (the "whsec_" prefix is stripped). The
webhook-signature header holds one or more space-separated "v1,<base64>" values.
"""

import base64
import hashlib
import hmac
import json
import time

TOLERANCE_SECONDS = 300


class WebhookVerificationError(Exception):
    pass


class WebhookPayloadError(Exception):
    """The signature is valid but the body is not a JSON object. Authentic, so it
    must not be answered 401 (pey would retry it forever)."""

    def __init__(self, message: str, webhook_id: str):
        super().__init__(message)
        self.webhook_id = webhook_id


def _header(headers: dict, name: str):
    for k, v in (headers or {}).items():
        if k.lower() == name:
            return v
    return None


def _secret_bytes(secret: str) -> bytes:
    raw = secret[len("whsec_"):] if secret.startswith("whsec_") else secret
    try:
        return base64.b64decode(raw, validate=True)
    except Exception as e:  # binascii.Error
        raise WebhookVerificationError("Webhook secret is not valid base64") from e


def sign(raw_body: str, secret: str, msg_id: str, timestamp) -> str:
    content = f"{msg_id}.{timestamp}.{raw_body}".encode()
    digest = hmac.new(_secret_bytes(secret), content, hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def verify(raw_body: str, headers: dict, secret: str, now: float | None = None) -> tuple[str, dict]:
    """Return (webhook_id, payload) or raise WebhookVerificationError."""
    msg_id = _header(headers, "webhook-id")
    timestamp = _header(headers, "webhook-timestamp")
    signatures = _header(headers, "webhook-signature")
    if not msg_id or not timestamp or not signatures:
        raise WebhookVerificationError("Missing webhook headers")

    try:
        ts = int(timestamp)
    except ValueError as e:
        raise WebhookVerificationError("Invalid webhook timestamp") from e
    now_s = int(now if now is not None else time.time())
    if abs(now_s - ts) > TOLERANCE_SECONDS:
        raise WebhookVerificationError("Webhook timestamp outside tolerance")

    expected = sign(raw_body, secret, msg_id, timestamp).encode()
    ok = False
    for part in signatures.split(" "):
        version, _, sig = part.partition(",")
        if version == "v1" and sig and hmac.compare_digest(sig.encode(), expected):
            ok = True
    if not ok:
        raise WebhookVerificationError("Invalid webhook signature")

    try:
        payload = json.loads(raw_body)
    except ValueError as e:
        raise WebhookPayloadError("Webhook body is not valid JSON", msg_id) from e
    if not isinstance(payload, dict):
        raise WebhookPayloadError("Webhook body is not a JSON object", msg_id)
    return msg_id, payload
