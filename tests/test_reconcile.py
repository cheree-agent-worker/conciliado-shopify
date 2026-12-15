"""Scheduled reconciliation: expiry, tags, auto-cancel, and never marking paid from polling."""

from conciliado import service
from conciliado.service import TAG_EXPIRED, TAG_REVIEW
from conciliado.store import CANCELLED, EXPIRED, PAID, REVIEW

from .conftest import ORDER_GID, make_order, qr_paid_payload, signed


def _charge(deps):
    service.create_charge(deps, make_order())
    return deps.store.charges_for_order(ORDER_GID)[0]


def test_live_charges_are_left_alone(deps):
    _charge(deps)
    deps.clock.t += 300
    assert service.reconcile(deps)["expired"] == 0


def test_expired_charge_is_marked_and_order_tagged(deps):
    c = _charge(deps)
    deps.clock.t += 600 + 121
    stats = service.reconcile(deps)
    assert stats["expired"] == 1
    assert deps.store.get_charge(c["charge_id"])["status"] == EXPIRED
    assert (ORDER_GID, (TAG_EXPIRED,)) in deps.shopify.tags
    assert deps.shopify.marked == []


def test_paid_on_pey_without_webhook_goes_to_review_not_paid(deps):
    """Golden rule: a polling response alone never marks an order paid."""
    c = _charge(deps)
    deps.pey.transactions[c["codi_qr_id"]] = [{"id": "01TXLOST", "status": "PAID", "amount": 150.5}]
    deps.clock.t += 600 + 121
    stats = service.reconcile(deps)
    assert stats["review"] == 1
    assert deps.store.get_charge(c["charge_id"])["status"] == REVIEW
    assert deps.shopify.marked == []
    assert (ORDER_GID, (TAG_REVIEW,)) in deps.shopify.tags
    assert "01TXLOST" in deps.shopify.orders[ORDER_GID]["note"]


def test_paid_transaction_already_received_by_webhook_is_not_flagged(deps):
    c = _charge(deps)
    body, h = signed(qr_paid_payload(c, txid="01TXOK"))
    service.handle_webhook(deps, body, h)
    deps.pey.transactions[c["codi_qr_id"]] = [{"id": "01TXOK", "status": "PAID"}]
    deps.clock.t += 600 + 121
    stats = service.reconcile(deps)
    assert stats["review"] == 0
    assert deps.store.get_charge(c["charge_id"])["status"] == PAID


def test_unpaid_order_is_cancelled_after_configured_minutes(deps):
    c = _charge(deps)
    deps.clock.t += 600 + 121  # 121 s after expiry
    service.reconcile(deps)
    deps.clock.t += 57 * 60  # 59 min 1 s after expiry
    assert service.reconcile(deps)["cancelled"] == 0
    deps.clock.t += 60  # just past 60 min after expiry
    assert service.reconcile(deps)["cancelled"] == 1
    assert deps.shopify.cancelled == [ORDER_GID]
    assert deps.store.get_charge(c["charge_id"])["status"] == CANCELLED
    assert service.reconcile(deps)["cancelled"] == 0  # idempotent


def test_late_payment_after_cancel_goes_to_review(deps):
    c = _charge(deps)
    deps.clock.t += 600 + 121
    service.reconcile(deps)
    deps.clock.t += 61 * 60
    service.reconcile(deps)
    body, h = signed(qr_paid_payload(c), ts=deps.now())
    assert service.handle_webhook(deps, body, h)[1] == {"outcome": REVIEW, "reason": "LATE_PAYMENT"}
    assert deps.shopify.marked == []


def test_buyer_coming_back_prevents_cancel(deps):
    old = _charge(deps)
    deps.clock.t += 600 + 121
    service.reconcile(deps)
    service.create_charge(deps, make_order())  # "Pagar mi pedido": new QR
    deps.clock.t += 61 * 60
    service.reconcile(deps)
    assert deps.shopify.cancelled == []
    assert deps.store.get_charge(old["charge_id"])["status"] != CANCELLED


def test_cancel_can_be_disabled(deps):
    object.__setattr__(deps.settings, "cancel_after_minutes", 0)
    _charge(deps)
    deps.clock.t += 600 + 121 + 120 * 60
    service.reconcile(deps)
    service.reconcile(deps)
    assert deps.shopify.cancelled == []


def test_expired_qr_paid_within_grace_still_counts(deps):
    """A payment confirmed by Banxico just before expiry may arrive after it."""
    c = _charge(deps)
    deps.clock.t += 600 + 121
    service.reconcile(deps)
    assert deps.store.get_charge(c["charge_id"])["status"] == EXPIRED
    body, h = signed(qr_paid_payload(c), ts=deps.now())
    assert service.handle_webhook(deps, body, h)[1] == {"outcome": PAID}
    assert deps.store.get_charge(c["charge_id"])["status"] == PAID
    assert deps.shopify.marked == [ORDER_GID]


def test_resent_verified_webhook_resolves_paid_without_webhook(deps):
    """The note tells the merchant to resend the webhook from pey; that must work."""
    c = _charge(deps)
    deps.pey.transactions[c["codi_qr_id"]] = [{"id": "01TXLOST", "status": "PAID"}]
    deps.clock.t += 600 + 121
    service.reconcile(deps)
    assert deps.store.get_charge(c["charge_id"])["status"] == REVIEW
    body, h = signed(qr_paid_payload(c, txid="01TXLOST"), ts=deps.now())
    assert service.handle_webhook(deps, body, h)[1] == {"outcome": PAID}
    assert deps.store.get_charge(c["charge_id"])["status"] == PAID
    assert deps.shopify.marked == [ORDER_GID]
    assert "Pago CoDi recibido" in deps.shopify.orders[ORDER_GID]["note"]
    # The review it resolved is gone from the order's tags.
    assert (ORDER_GID, (TAG_EXPIRED, TAG_REVIEW)) in deps.shopify.untags


def test_already_paid_review_keeps_its_tag_after_resync(deps):
    """A second payment's codi-revisar must survive the first payment's resync."""
    c = _charge(deps)
    deps.shopify.fail_next = 1  # first payment's Shopify sync fails and is retried later
    body, h = signed(qr_paid_payload(c, txid="01TXA"), msg_id="m1")
    service.handle_webhook(deps, body, h)
    body, h = signed(qr_paid_payload(c, txid="01TXB"), msg_id="m2")
    assert service.handle_webhook(deps, body, h)[1]["reason"] == "ALREADY_PAID"
    service.reconcile(deps)
    assert deps.shopify.marked == [ORDER_GID]
    assert all(TAG_REVIEW not in tags for _, tags in deps.shopify.untags)


def test_amount_mismatch_review_is_not_resolved_by_another_payment(deps):
    c = _charge(deps)
    body, h = signed(qr_paid_payload(c, amount=1.0, txid="01TXLOW"), msg_id="m1")
    service.handle_webhook(deps, body, h)
    body, h = signed(qr_paid_payload(c, txid="01TXFULL"), msg_id="m2")
    assert service.handle_webhook(deps, body, h)[1] == {"outcome": REVIEW, "reason": "NOT_PAYABLE"}
    assert deps.shopify.marked == []
