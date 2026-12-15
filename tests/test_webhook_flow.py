"""POST /webhooks/pey end to end against moto DynamoDB: dedupe, amount match, review."""

from conciliado import service
from conciliado.service import TAG_PAID, TAG_REVIEW
from conciliado.store import PAID, REVIEW

from .conftest import ORDER_GID, make_order, qr_paid_payload, signed


def _charge(deps):
    service.create_charge(deps, make_order())
    return deps.store.charges_for_order(ORDER_GID)[0]


def test_valid_payment_marks_charge_and_order_paid(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge))
    status, res = service.handle_webhook(deps, body, h)
    assert (status, res) == (200, {"outcome": PAID})
    assert deps.store.get_charge(charge["charge_id"])["status"] == PAID
    assert deps.shopify.marked == [ORDER_GID]
    assert (ORDER_GID, (TAG_PAID,)) in deps.shopify.tags
    note = deps.shopify.orders[ORDER_GID]["note"]
    assert "01TXPAID0001" in note and "0192191042" in note and "40012" in note
    p = deps.store.get_payment("01TXPAID0001")
    assert p["outcome"] == PAID and "sync_pending" not in p
    assert service.status_view(deps, ORDER_GID)["status"] == "PAID"


def test_invalid_signature_writes_nothing(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge))
    h["webhook-signature"] = "v1,Zm9yZ2Vk"
    status, _ = service.handle_webhook(deps, body, h)
    assert status == 401
    assert deps.store.get_charge(charge["charge_id"])["status"] == "PENDING"
    assert deps.store.get_payment("01TXPAID0001") is None
    assert deps.shopify.marked == []


def test_expired_timestamp_is_rejected(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge), ts=deps.now() - 301)
    assert service.handle_webhook(deps, body, h)[0] == 401
    assert deps.shopify.marked == []


def test_replayed_webhook_id_is_a_noop(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge))
    assert service.handle_webhook(deps, body, h)[1] == {"outcome": PAID}
    assert service.handle_webhook(deps, body, h) == (200, {"duplicate": True})
    assert deps.shopify.marked == [ORDER_GID]


def test_same_transaction_with_new_webhook_id_is_a_noop(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge), msg_id="msg_a")
    service.handle_webhook(deps, body, h)
    body, h = signed(qr_paid_payload(charge), msg_id="msg_b")
    assert service.handle_webhook(deps, body, h) == (200, {"duplicate": True})
    assert deps.shopify.marked == [ORDER_GID]


def test_amount_mismatch_goes_to_review_and_is_not_marked_paid(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge, amount=150.49))
    status, res = service.handle_webhook(deps, body, h)
    assert (status, res) == (200, {"outcome": REVIEW, "reason": "AMOUNT_MISMATCH"})
    assert deps.store.get_charge(charge["charge_id"])["status"] == REVIEW
    assert deps.shopify.marked == []
    assert (ORDER_GID, (TAG_REVIEW,)) in deps.shopify.tags
    assert "no coincide" in deps.shopify.orders[ORDER_GID]["note"]
    p = deps.store.get_payment("01TXPAID0001")
    assert p["amount_centavos"] == 15049 and p["expected_centavos"] == 15050
    assert service.status_view(deps, ORDER_GID)["status"] == "REVIEW"


def test_overpayment_also_goes_to_review(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge, amount=150.51))
    assert service.handle_webhook(deps, body, h)[1]["reason"] == "AMOUNT_MISMATCH"
    assert deps.shopify.marked == []


def test_second_payment_on_paid_order_goes_to_review(deps):
    """pey QRs can be paid more than once until they expire."""
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge, txid="01TXA"), msg_id="m1")
    service.handle_webhook(deps, body, h)
    body, h = signed(qr_paid_payload(charge, txid="01TXB"), msg_id="m2")
    status, res = service.handle_webhook(deps, body, h)
    assert res == {"outcome": REVIEW, "reason": "ALREADY_PAID"}
    assert deps.shopify.marked == [ORDER_GID]
    assert deps.store.get_charge(charge["charge_id"])["status"] == PAID


def test_unknown_charge_goes_to_review(deps):
    payload = qr_paid_payload({"charge_id": "ch_nope", "amount_centavos": 100, "codi_qr_id": "IDC999"})
    body, h = signed(payload)
    assert service.handle_webhook(deps, body, h)[1] == {"outcome": REVIEW, "reason": "UNKNOWN_CHARGE"}
    assert deps.shopify.marked == []
    # Order id from externalMetadata still lets the merchant see it on the order.
    assert (ORDER_GID, (TAG_REVIEW,)) in deps.shopify.tags


def test_matches_by_codi_qr_id_when_metadata_is_missing(deps):
    charge = _charge(deps)
    payload = qr_paid_payload(charge)
    payload["metadata"] = {"trackingKey": "x"}
    body, h = signed(payload)
    assert service.handle_webhook(deps, body, h)[1] == {"outcome": PAID}


def test_push_payment_is_matched_by_transaction_id(deps):
    service.create_charge(deps, make_order(), method="push", phone="55 1234 5678")
    charge = deps.store.charges_for_order(ORDER_GID)[0]
    assert charge["kind"] == "push"
    # Shape from https://docs.pey.mx/docs/webhooks/codi/pn/ (no codiQrId).
    payload = {
        "amount": 150.5, "apiKeyId": "k", "concept": "Pedido #1042", "datePaid": deps.now(),
        "metadata": {"trackingKey": "t", "bankCode": 40012, "externalMetadata": {}},
        "numRef": "1042", "transactionId": charge["pey_ref"], "type": "codi.pn.payment_received",
    }
    body, h = signed(payload)
    assert service.handle_webhook(deps, body, h)[1] == {"outcome": PAID}
    assert deps.shopify.marked == [ORDER_GID]


def test_shopify_outage_keeps_payment_and_reconciler_retries(deps):
    charge = _charge(deps)
    deps.shopify.fail_next = 1
    body, h = signed(qr_paid_payload(charge))
    assert service.handle_webhook(deps, body, h) == (200, {"outcome": PAID})
    assert deps.store.get_charge(charge["charge_id"])["status"] == PAID  # DB is the source of truth
    assert deps.shopify.marked == []
    assert deps.store.get_payment("01TXPAID0001")["sync_pending"] == "1"
    stats = service.reconcile(deps)
    assert stats["resynced"] == 1
    assert deps.shopify.marked == [ORDER_GID]
    assert deps.store.payments_pending_sync() == []


def test_order_changed_in_shopify_downgrades_to_review(deps):
    charge = _charge(deps)
    deps.shopify.orders[ORDER_GID]["cancelledAt"] = "2027-01-15T07:30:00Z"
    body, h = signed(qr_paid_payload(charge))
    service.handle_webhook(deps, body, h)
    assert deps.shopify.marked == []
    assert deps.store.get_payment("01TXPAID0001")["outcome"] == REVIEW
    assert deps.store.get_charge(charge["charge_id"])["status"] == REVIEW
    assert (ORDER_GID, (TAG_REVIEW,)) in deps.shopify.tags


def test_infrastructure_error_releases_webhook_id_for_retry(deps):
    import pytest
    from botocore.exceptions import ClientError

    charge = _charge(deps)

    def ddb_down(charge_id):
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "x"}}, "GetItem")

    deps.store.get_charge = ddb_down
    body, h = signed(qr_paid_payload(charge))
    with pytest.raises(ClientError):
        service.handle_webhook(deps, body, h)
    # The same webhook-id is accepted again on retry (not silently deduped).
    assert deps.store.record_event("msg_1", "x", deps.now()) is True


def _assert_malformed_review(deps, charge, res, key):
    assert res == {"outcome": REVIEW, "reason": "MALFORMED"}
    assert deps.store.event_seen("msg_1")  # answered 200 and recorded: pey stops retrying
    p = deps.store.get_payment(key)
    assert p["outcome"] == REVIEW and p["review_reason"] == "MALFORMED"
    assert "amount_centavos" not in p or p["amount_centavos"] == charge["amount_centavos"]
    assert deps.store.get_charge(charge["charge_id"])["status"] == REVIEW
    assert deps.shopify.marked == []
    assert (ORDER_GID, (TAG_REVIEW,)) in deps.shopify.tags
    assert "datos incompletos" in deps.shopify.orders[ORDER_GID]["note"]
    assert deps.store.payments_pending_sync() == []


def test_sub_centavo_amount_goes_to_review_as_malformed(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge, amount=10.005))
    status, res = service.handle_webhook(deps, body, h)
    assert status == 200
    _assert_malformed_review(deps, charge, res, "01TXPAID0001")
    p = deps.store.get_payment("01TXPAID0001")
    assert p["amount_raw"] == "10.005"
    assert "10.005 (sin validar)" in deps.shopify.orders[ORDER_GID]["note"]


def test_non_numeric_amount_goes_to_review_as_malformed(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge, amount="not-a-number"))
    status, res = service.handle_webhook(deps, body, h)
    assert status == 200
    _assert_malformed_review(deps, charge, res, "01TXPAID0001")


def test_missing_transaction_id_goes_to_review_keyed_by_webhook_id(deps):
    charge = _charge(deps)
    payload = qr_paid_payload(charge)
    del payload["transactionId"]
    body, h = signed(payload)
    status, res = service.handle_webhook(deps, body, h)
    assert status == 200
    _assert_malformed_review(deps, charge, res, "malformed#msg_1")
    assert deps.store.get_payment("malformed#msg_1")["amount_centavos"] == charge["amount_centavos"]
    # A redelivery of the same webhook is a no-op.
    assert service.handle_webhook(deps, body, h) == (200, {"duplicate": True})


def test_non_string_transaction_id_and_bad_date_do_not_crash(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge, transactionId=12345, datePaid="ayer"))
    status, res = service.handle_webhook(deps, body, h)
    assert (status, res) == (200, {"outcome": REVIEW, "reason": "MALFORMED"})



def test_signed_non_object_body_is_answered_200_not_retried(deps):
    from conciliado.webhook_verify import sign

    from .conftest import NOW, WEBHOOK_SECRET

    for body in ("not json", "[1, 2]"):
        h = {"webhook-id": "msg_bad", "webhook-timestamp": str(NOW), "webhook-signature": "v1," + sign(body, WEBHOOK_SECRET, "msg_bad", NOW)}
        assert service.handle_webhook(deps, body, h) == (200, {"ignored": "malformed body"})
    assert deps.store.event_seen("msg_bad")
    assert deps.shopify.marked == [] and deps.store.payments_pending_sync() == []

def test_bad_date_paid_alone_does_not_block_a_valid_payment(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge, datePaid=None))
    assert service.handle_webhook(deps, body, h) == (200, {"outcome": PAID})


def test_paid_removes_stale_expired_tag_but_keeps_review(deps):
    charge = _charge(deps)
    body, h = signed(qr_paid_payload(charge))
    service.handle_webhook(deps, body, h)
    assert deps.shopify.untags == [(ORDER_GID, ("codi-vencido",))]


def test_other_event_types_are_ignored(deps):
    body, h = signed({"type": "bank_account.updated", "id": "x"})
    assert service.handle_webhook(deps, body, h) == (200, {"ignored": "bank_account.updated"})


def test_transaction_infrastructure_errors_raise_instead_of_review(deps):
    """A throttled/invalid transaction must not be mistaken for 'already paid'."""
    import pytest
    from botocore.exceptions import ClientError

    charge = _charge(deps)

    def throttled(**kw):
        raise ClientError(
            {"Error": {"Code": "TransactionCanceledException", "Message": "x"},
             "CancellationReasons": [{"Code": "None"}, {"Code": "ThrottlingError"}, {"Code": "None"}]},
            "TransactWriteItems",
        )

    deps.store._client.transact_write_items = throttled
    body, h = signed(qr_paid_payload(charge))
    with pytest.raises(ClientError):
        service.handle_webhook(deps, body, h)
    assert deps.store.get_payment("01TXPAID0001") is None
    assert deps.store.record_event("msg_1", "x", deps.now()) is True  # pey's retry will be processed
