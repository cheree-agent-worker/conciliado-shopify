import base64
import json

import pytest

from conciliado.webhook_verify import WebhookPayloadError, WebhookVerificationError, sign, verify

from .conftest import NOW, WEBHOOK_SECRET, signed

BODY = {"type": "codi.qr.payment_received", "amount": 150}


def test_valid_signature():
    body, h = signed(BODY)
    msg_id, payload = verify(body, h, WEBHOOK_SECRET, now=NOW)
    assert msg_id == "msg_1"
    assert payload == BODY


def test_headers_are_case_insensitive():
    body, h = signed(BODY)
    h = {k.title(): v for k, v in h.items()}  # API Gateway may pass Webhook-Id etc.
    assert verify(body, h, WEBHOOK_SECRET, now=NOW)[0] == "msg_1"


def test_rejects_tampered_body():
    body, h = signed(BODY)
    with pytest.raises(WebhookVerificationError):
        verify(body.replace("150", "1500"), h, WEBHOOK_SECRET, now=NOW)


def test_rejects_wrong_secret():
    body, h = signed(BODY)
    other = "whsec_" + base64.b64encode(b"another-key").decode()
    with pytest.raises(WebhookVerificationError):
        verify(body, h, other, now=NOW)


def test_rejects_missing_headers():
    body, h = signed(BODY)
    for k in list(h):
        partial = {x: y for x, y in h.items() if x != k}
        with pytest.raises(WebhookVerificationError):
            verify(body, partial, WEBHOOK_SECRET, now=NOW)


def test_rejects_expired_and_future_timestamps():
    body, h = signed(BODY, ts=NOW - 301)
    with pytest.raises(WebhookVerificationError, match="tolerance"):
        verify(body, h, WEBHOOK_SECRET, now=NOW)
    body, h = signed(BODY, ts=NOW + 301)
    with pytest.raises(WebhookVerificationError, match="tolerance"):
        verify(body, h, WEBHOOK_SECRET, now=NOW)
    body, h = signed(BODY, ts=NOW - 300)
    assert verify(body, h, WEBHOOK_SECRET, now=NOW)


def test_rejects_replayed_signature_with_new_timestamp():
    """Re-sending an old signature with a fresh timestamp header fails: the timestamp is signed."""
    body, h = signed(BODY, ts=NOW - 1000)
    h["webhook-timestamp"] = str(NOW)
    with pytest.raises(WebhookVerificationError, match="signature"):
        verify(body, h, WEBHOOK_SECRET, now=NOW)


def test_accepts_one_of_several_signatures_and_ignores_other_versions():
    body, h = signed(BODY)
    h["webhook-signature"] = f"v1,AAAA v2,zzz {h['webhook-signature']}"
    assert verify(body, h, WEBHOOK_SECRET, now=NOW)


def test_secret_without_prefix_and_non_json_body():
    raw_secret = WEBHOOK_SECRET.removeprefix("whsec_")
    body = "not json"
    h = {"webhook-id": "m", "webhook-timestamp": str(NOW), "webhook-signature": "v1," + sign(body, raw_secret, "m", NOW)}
    with pytest.raises(WebhookPayloadError, match="JSON") as exc:
        verify(body, h, raw_secret, now=NOW)
    assert exc.value.webhook_id == "m"


def test_standard_webhooks_reference_vector():
    """Vector from the Standard Webhooks spec test suite."""
    secret = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
    msg_id = "msg_p5jXN8AQM9LWM0D4loKWxJek"
    ts = 1614265330
    body = '{"test": 2432232314}'
    assert sign(body, secret, msg_id, ts) == "g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="
    h = {"webhook-id": msg_id, "webhook-timestamp": str(ts), "webhook-signature": "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="}
    assert verify(body, h, secret, now=ts)[1] == json.loads(body)
