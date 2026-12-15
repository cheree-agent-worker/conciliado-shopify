"""POST /charges and GET /status/{token} logic."""

import pytest

from conciliado import service, status_token
from conciliado.service import ApiError
from conciliado.store import PENDING, SUPERSEDED

from .conftest import ORDER_GID, make_order


def test_qr_charge_uses_server_side_order_amount_and_metadata(deps):
    view = service.create_charge(deps, make_order())
    call = deps.pey.qr_calls[0]
    assert call["amount_centavos"] == 15050
    assert call["expiration_seconds"] == 600
    assert call["num_ref"] == "1042"
    assert call["concept"] == "Pedido #1042"
    assert call["bank_account_id"] == "01TESTBANKACCOUNT"
    assert call["metadata"]["orderId"] == "5551234"
    assert call["metadata"]["chargeId"].startswith("ch_")
    assert view["status"] == PENDING
    assert view["qrString"].startswith("{")
    assert view["amountLabel"] == "$150.50 MXN"
    assert view["expiresAt"] == deps.now() + 600
    assert status_token.parse(deps.secrets.status_token_secret, view["statusToken"]) == ORDER_GID


def test_create_is_idempotent_while_charge_is_live(deps):
    a = service.create_charge(deps, make_order())
    b = service.create_charge(deps, make_order())
    assert len(deps.pey.qr_calls) == 1
    assert a["qrString"] == b["qrString"]


def test_new_charge_after_expiry(deps):
    service.create_charge(deps, make_order())
    deps.clock.t += 600
    service.create_charge(deps, make_order())
    assert len(deps.pey.qr_calls) == 2


def test_changed_total_supersedes_old_charge(deps):
    service.create_charge(deps, make_order())
    old = deps.store.charges_for_order(ORDER_GID)[0]
    deps.clock.t += 5
    changed = make_order(totalOutstandingSet={"shopMoney": {"amount": "99.00", "currencyCode": "MXN"}})
    view = service.create_charge(deps, changed)
    assert view["amountCentavos"] == 9900
    assert deps.store.get_charge(old["charge_id"])["status"] == SUPERSEDED


@pytest.mark.parametrize(
    "over, code",
    [
        ({"paymentGatewayNames": ["shopify_payments"]}, "NOT_THIS_METHOD"),
        ({"cancelledAt": "2027-01-15T07:10:00Z"}, "ORDER_CANCELLED"),
        ({"currencyCode": "USD"}, "NOT_MXN"),
        ({"createdAt": "2026-12-01T00:00:00Z"}, "ORDER_TOO_OLD"),
        ({"displayFinancialStatus": "REFUNDED"}, "NOT_PENDING"),
        ({"totalOutstandingSet": {"shopMoney": {"amount": "0.00"}}}, "NOTHING_DUE"),
    ],
)
def test_rejects_orders_that_are_not_payable(deps, over, code):
    with pytest.raises(ApiError) as e:
        service.create_charge(deps, make_order(**over))
    assert e.value.code == code
    assert deps.pey.qr_calls == []


def test_order_paid_by_other_means_is_not_charged(deps):
    with pytest.raises(ApiError) as e:
        service.create_charge(deps, make_order(displayFinancialStatus="PAID"))
    assert e.value.code == "NOT_PENDING"
    assert deps.pey.qr_calls == []


def test_push_requires_flag_and_valid_phone(deps):
    with pytest.raises(ApiError) as e:
        service.create_charge(deps, make_order(phone=None), method="push", phone="123")
    assert e.value.code == "INVALID_PHONE"
    view = service.create_charge(deps, make_order(), method="push", phone="+52 55 1234 5678")
    assert deps.pey.push_calls[0]["phone_number"] == "5512345678"
    assert view["method"] == "push" and "qrString" not in view
    object.__setattr__(deps.settings, "push_enabled", False)
    with pytest.raises(ApiError) as e:
        service.create_charge(deps, make_order(id="gid://shopify/Order/9"), method="push")
    assert e.value.code == "PUSH_DISABLED"


def test_concurrent_creation_is_serialized_by_lease(deps):
    assert deps.store.acquire_lease(ORDER_GID, deps.now())
    with pytest.raises(ApiError) as e:
        service.create_charge(deps, make_order())
    assert e.value.code == "BUSY"
    deps.clock.t += 21  # lease expired
    service.create_charge(deps, make_order())
    assert len(deps.pey.qr_calls) == 1


def test_status_token_cannot_be_forged(deps):
    service.create_charge(deps, make_order())
    with pytest.raises(ApiError):
        service.status_for_token(deps, "5551234.forged")
    with pytest.raises(ApiError):
        service.status_for_token(deps, "5551235." + status_token.make("other", ORDER_GID).split(".")[1])
    token = status_token.make(deps.secrets.status_token_secret, ORDER_GID)
    assert service.status_for_token(deps, token)["status"] == PENDING


def test_status_shows_expired_after_deadline_without_writing(deps):
    view = service.create_charge(deps, make_order())
    deps.clock.t += 601
    assert service.status_for_token(deps, view["statusToken"])["status"] == "EXPIRED"
    assert deps.store.charges_for_order(ORDER_GID)[0]["status"] == PENDING


def test_hosted_lookup_requires_matching_email(deps):
    order = service.find_order_for_buyer(deps, "#1042", " compradora@example.com ")
    assert order["id"] == ORDER_GID
    for number, email in (("1042", "otra@example.com"), ("1043", "compradora@example.com"), ("abc", "x"), ("1042", "")):
        with pytest.raises(ApiError) as e:
            service.find_order_for_buyer(deps, number, email)
        assert e.value.status == 404


def test_extension_order_id_is_normalized(deps):
    order = service.order_for_extension(deps, "gid://shopify/OrderIdentity/5551234")
    assert order["id"] == ORDER_GID


def test_extension_only_charges_recent_orders(deps):
    deps.clock.t += 30 * 60  # order is now exactly 60 min old: still allowed
    assert service.order_for_extension(deps, "5551234")["id"] == ORDER_GID
    deps.clock.t += 1
    with pytest.raises(ApiError) as e:
        service.order_for_extension(deps, "5551234")
    assert e.value.code == "USE_PAY_PAGE" and "Pagar mi pedido" in e.value.message


def test_views_carry_server_time(deps):
    view = service.create_charge(deps, make_order())
    assert view["serverNow"] == deps.now()
    deps.clock.t += 7
    assert service.status_for_token(deps, view["statusToken"])["serverNow"] == deps.now()
    with pytest.raises(ApiError):
        service.order_for_extension(deps, "gid://shopify/Order/not-a-number")


def test_first_response_does_not_depend_on_gsi_freshness(deps, monkeypatch):
    """Real GSIs are eventually consistent: the reply must come from the charge just written."""
    monkeypatch.setattr(deps.store, "charges_for_order", lambda gid: [])
    view = service.create_charge(deps, make_order())
    assert view["status"] == PENDING and view["qrString"]


def test_no_new_charge_while_a_payment_is_under_review(deps):
    service.create_charge(deps, make_order())
    c = deps.store.charges_for_order(ORDER_GID)[0]
    deps.store.set_charge_status(c["charge_id"], "REVIEW", (PENDING,), review_reason="AMOUNT_MISMATCH")
    deps.clock.t += 700
    view = service.create_charge(deps, make_order())
    assert view["status"] == "REVIEW"
    assert len(deps.pey.qr_calls) == 1
