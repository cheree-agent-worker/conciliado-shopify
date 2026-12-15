"""Business logic. Golden rule: only a verified pey webhook marks a charge PAID.

The buyer's browser never decides anything; status polling and the scheduled
reconciler only read pey, and when pey reports a payment we never got a webhook
for, the charge goes to REVIEW ("a revisar"), never to PAID.
"""

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from . import status_token
from .config import Secrets, Settings
from .money import format_mxn, to_centavos
from .pey import PeyClient
from .shopify import ORDER_GID_PREFIX, ShopifyAdmin, order_gid_from_any
from .store import CANCELLED, EXPIRED, PAID, PENDING, REVIEW, SUPERSEDED, Store
from .webhook_verify import WebhookPayloadError, WebhookVerificationError, verify

QR_EVENT = "codi.qr.payment_received"
PUSH_EVENT = "codi.pn.payment_received"

TAG_PAID = "codi-pagado"
TAG_REVIEW = "codi-revisar"
TAG_EXPIRED = "codi-vencido"

REVIEW_LABELS = {
    "UNKNOWN_CHARGE": "pago sin cobro asociado",
    "AMOUNT_MISMATCH": "el monto recibido no coincide con el pedido",
    "LATE_PAYMENT": "pago a un cobro cancelado o reemplazado",
    "ALREADY_PAID": "pago adicional a un pedido ya pagado",
    "NOT_PAYABLE": "pago a un cobro que ya no estaba pendiente",
    "ORDER_CHANGED": "el pedido cambió o se canceló antes de recibir el pago",
    "PAID_WITHOUT_WEBHOOK": "pey reporta un pago sin webhook verificado",
    "MALFORMED": "pey envió el pago con datos incompletos o inválidos",
}


def log(event: str, **fields) -> None:
    """One JSON line per decision, for CloudWatch. Never pass secrets here."""
    print(json.dumps({"event": event, **fields}, default=str, ensure_ascii=False))


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass
class Deps:
    settings: Settings
    secrets: Secrets
    store: Store
    pey: PeyClient
    shopify: ShopifyAdmin
    clock: Callable[[], float] = field(default=time.time)

    def now(self) -> int:
        return int(self.clock())


# --- charges ------------------------------------------------------------------


def _parse_iso(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _check_payable(deps: Deps, order: dict) -> int:
    """Validate an order for a CoDi charge. Returns the amount in centavos, taken
    from the order on the server (never from the client)."""
    gateways = [g.lower() for g in order.get("paymentGatewayNames") or []]
    if not any(deps.settings.payment_method_name.lower() in g for g in gateways):
        raise ApiError(422, "NOT_THIS_METHOD", "Este pedido no se pagó con CoDi.")
    if order.get("cancelledAt"):
        raise ApiError(409, "ORDER_CANCELLED", "Este pedido fue cancelado.")
    if order.get("currencyCode") != "MXN":
        raise ApiError(422, "NOT_MXN", "Solo se pueden cobrar pedidos en pesos mexicanos.")
    created = order.get("createdAt")
    if created and deps.now() - _parse_iso(created) > deps.settings.order_max_age_days * 86400:
        raise ApiError(409, "ORDER_TOO_OLD", "Este pedido es muy antiguo para pagarlo en línea. Contacta a la tienda.")
    if order.get("displayFinancialStatus") != "PENDING":
        raise ApiError(409, "NOT_PENDING", "Este pedido no tiene un pago pendiente.")
    outstanding = ((order.get("totalOutstandingSet") or {}).get("shopMoney") or {}).get("amount")
    amount = to_centavos(outstanding or "0")
    if amount <= 0:
        raise ApiError(409, "NOTHING_DUE", "Este pedido no tiene saldo pendiente.")
    return amount


def status_view(deps: Deps, order_gid: str, order: dict | None = None, charges: list[dict] | None = None) -> dict:
    """Read-only view of an order's payment state for the buyer. Pass `charges`
    (newest first) when they are already known: the by_order GSI is eventually
    consistent and may not yet list a charge written a moment ago."""
    if charges is None:
        charges = deps.store.charges_for_order(order_gid)
    now = deps.now()
    view = {
        "statusToken": status_token.make(deps.secrets.status_token_secret, order_gid),
        "pushAvailable": deps.settings.push_enabled,
        "serverNow": now,  # lets the client run the countdown on server time, not the device clock
    }
    if order:
        view["orderName"] = order.get("name")
        view["shopName"] = order.get("shopName")
    paid = next((c for c in charges if c["status"] == PAID), None)
    review = next((c for c in charges if c["status"] == REVIEW), None)
    current = paid or review or (charges[0] if charges else None)
    if current is None:
        view["status"] = "NONE"
        return view
    status = current["status"]
    if status == PENDING and current["expires_at"] <= now:
        status = EXPIRED  # display only; the reconciler does the write
    if status == SUPERSEDED:
        status = EXPIRED
    view.update(
        status=status,
        method=current["kind"],
        orderName=view.get("orderName") or current.get("order_name"),
        shopName=view.get("shopName") or current.get("shop_name"),
        amountCentavos=current["amount_centavos"],
        amountLabel=format_mxn(current["amount_centavos"]),
        expiresAt=current["expires_at"],
    )
    if status == PENDING and current["kind"] == "qr":
        view["qrString"] = current["qr_string"]
    if status == PAID:
        view["paidAt"] = current.get("paid_at")
    return view


def create_charge(deps: Deps, order: dict, method: str = "qr", phone: str | None = None) -> dict:
    order_gid = order["id"]
    if deps.store.order_paid_by(order_gid):
        return status_view(deps, order_gid, order)  # paid through us: show "Pago recibido"
    amount = _check_payable(deps, order)
    if method == "push":
        if not deps.settings.push_enabled:
            raise ApiError(400, "PUSH_DISABLED", "El cobro a tu app bancaria no está disponible en esta tienda.")
        digits = "".join(ch for ch in (phone or "") if ch.isdigit())[-10:]
        if len(digits) != 10:
            raise ApiError(400, "INVALID_PHONE", "Escribe un celular de 10 dígitos.")
        phone = digits
    elif method != "qr":
        raise ApiError(400, "INVALID_METHOD", "Método de cobro no válido.")

    now = deps.now()
    existing = deps.store.charges_for_order(order_gid)
    for c in existing:
        if c["status"] in (PAID, REVIEW):
            # Paid, or a payment the merchant must review: never issue another charge.
            return status_view(deps, order_gid, order, existing)
        if c["status"] == PENDING and c["kind"] == method and c["amount_centavos"] == amount and c["expires_at"] > now + 60:
            return status_view(deps, order_gid, order, [c])  # idempotent: reuse the live charge

    if not deps.store.acquire_lease(order_gid, now):
        raise ApiError(409, "BUSY", "Estamos generando tu cobro, intenta de nuevo en un momento.")
    try:
        # A charge for a different (old) total is no longer valid for this order.
        for c in existing:
            if c["status"] == PENDING and c["amount_centavos"] != amount:
                deps.store.set_charge_status(c["charge_id"], SUPERSEDED, (PENDING,), superseded_at=now)

        charge_id = "ch_" + uuid.uuid4().hex[:24]
        concept = f"Pedido {order['name']}"
        num_ref = str(order["number"])[-7:]
        metadata = {
            "chargeId": charge_id,
            "orderId": order_gid.removeprefix(ORDER_GID_PREFIX),
            "orderName": str(order["name"]),
        }
        common = dict(
            amount_centavos=amount,
            concept=concept,
            num_ref=num_ref,
            metadata=metadata,
            bank_account_id=deps.secrets.pey_bank_account_id,
        )
        charge = {
            "charge_id": charge_id,
            "order_gid": order_gid,
            "order_name": str(order["name"]),
            "shop_name": order.get("shopName") or "",
            "amount_centavos": amount,
            "status": PENDING,
            "kind": method,
            "created_at": now,
        }
        if method == "qr":
            expiration = deps.settings.qr_expiration_seconds
            res = deps.pey.create_qr(expiration_seconds=expiration, **common)
            charge.update(pey_ref=res["codi_qr_id"], codi_qr_id=res["codi_qr_id"], qr_string=res["qr_string"])
        else:
            expiration = deps.settings.push_expiration_seconds
            res = deps.pey.send_push(phone_number=phone, expiration_seconds=expiration, **common)
            # Note: no payments row is written here; the webhook's transactionId must stay free.
            charge.update(pey_ref=res["transaction_id"], phone_last4=phone[-4:])
        charge["expires_at"] = now + expiration
        deps.store.put_charge(charge)
        log("charge_created", charge_id=charge_id, order=order["name"], kind=method, amount_centavos=amount, pey_ref=charge["pey_ref"])
    finally:
        deps.store.release_lease(order_gid)
    return status_view(deps, order_gid, order, [charge])


def status_for_token(deps: Deps, token: str) -> dict:
    order_gid = status_token.parse(deps.secrets.status_token_secret, token)
    if not order_gid:
        raise ApiError(404, "NOT_FOUND", "No encontramos este cobro.")
    return status_view(deps, order_gid)


def find_order_for_buyer(deps: Deps, order_number, email: str) -> dict:
    """Hosted "Pagar mi pedido" lookup: order number + email must both match."""
    not_found = ApiError(404, "NOT_FOUND", "No encontramos un pedido pendiente con esos datos.")
    try:
        number = int(str(order_number).strip().lstrip("#"))
    except ValueError:
        raise not_found
    email = (email or "").strip().lower()
    if not email:
        raise not_found
    order = deps.shopify.find_order_by_number(number)
    if not order or (order.get("email") or "").strip().lower() != email:
        raise not_found
    return order


def order_for_extension(deps: Deps, order_id) -> dict:
    order_gid = order_gid_from_any(order_id)
    if not order_gid:
        raise ApiError(400, "INVALID_ORDER", "Pedido no válido.")
    order = deps.shopify.get_order(order_gid)
    if not order:
        raise ApiError(404, "NOT_FOUND", "No encontramos este pedido.")
    # A session token proves the shop, not the order. The thank-you page is shown right
    # after checkout, so only recent orders can be charged from it; older ones go through
    # the hosted /pay page (order number + email).
    created = order.get("createdAt")
    max_age = deps.settings.extension_order_max_age_minutes * 60
    if not created or deps.now() - _parse_iso(created) > max_age:
        raise ApiError(409, "USE_PAY_PAGE", "Para pagar este pedido usa la liga \"Pagar mi pedido\" de tu correo de confirmación.")
    return order


# --- webhooks -----------------------------------------------------------------


def handle_webhook(deps: Deps, raw_body: str, headers: dict) -> tuple[int, dict]:
    try:
        webhook_id, payload = verify(raw_body, headers, deps.secrets.pey_webhook_secret, now=deps.clock())
    except WebhookVerificationError as e:
        log("webhook_rejected", reason=str(e))
        return 401, {"error": "invalid signature"}
    except WebhookPayloadError as e:
        # Correctly signed but not a JSON object: nothing to match it to. Answer 200 and
        # record the webhook-id so pey stops retrying; the log keeps it visible.
        deps.store.record_event(e.webhook_id, "malformed_body", deps.now())  # no-op if already seen
        log("webhook_malformed_body", webhook_id=e.webhook_id, reason=str(e))
        return 200, {"ignored": "malformed body"}
    if deps.store.event_seen(webhook_id):
        log("webhook_duplicate", webhook_id=webhook_id)
        return 200, {"duplicate": True}
    # Processing is idempotent on its own (conditional writes keyed by transactionId),
    # so the webhook-id is recorded only after it succeeds. An exception or a Lambda
    # timeout leaves it unrecorded and pey's retry is processed normally.
    result = _process_payment_event(deps, webhook_id, payload)
    deps.store.record_event(webhook_id, str(payload.get("type")), deps.now())
    return 200, result


def _parse_amount(value) -> int | None:
    """Webhook amount (pesos) -> centavos, or None if it is not a valid amount."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return to_centavos(value)
    except ValueError:  # negative, non-finite or sub-centavo (e.g. 10.005)
        return None


def _process_payment_event(deps: Deps, webhook_id: str, p: dict) -> dict:
    """Decide PAID or REVIEW for a verified payment event. Input problems never raise:
    a malformed (but correctly signed) payload is recorded as REVIEW/MALFORMED so pey
    stops retrying. Only infrastructure errors (DynamoDB) propagate as exceptions."""
    event_type = p.get("type")
    if event_type not in (QR_EVENT, PUSH_EVENT):
        log("webhook_ignored", webhook_id=webhook_id, type=event_type)
        return {"ignored": event_type}
    raw_txid = p.get("transactionId")
    txid = raw_txid if isinstance(raw_txid, str) and raw_txid else None
    amount = _parse_amount(p.get("amount"))
    meta = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
    ext = meta.get("externalMetadata") if isinstance(meta.get("externalMetadata"), dict) else {}
    date_paid = p.get("datePaid")
    date_paid = int(date_paid) if isinstance(date_paid, (int, float)) and not isinstance(date_paid, bool) else 0

    charge = deps.store.get_charge(str(ext.get("chargeId") or ""))
    if charge is None:
        ref = p.get("codiQrId") if event_type == QR_EVENT else txid
        charge = deps.store.charge_by_pey_ref(str(ref)) if ref else None

    now = deps.now()
    order_gid = charge["order_gid"] if charge else order_gid_from_any(ext.get("orderId"))
    payment = {
        # Without a transactionId the record is keyed by the webhook-id; "#" never
        # appears in a pey ULID, so the two key spaces cannot collide.
        "transaction_id": txid or f"malformed#{webhook_id}",
        "webhook_id": webhook_id,
        "event_type": event_type,
        "date_paid": date_paid,
        "received_at": now,
        "sync_pending": "1",
    }
    for key, value in (
        ("amount_centavos", amount),
        ("charge_id", charge and charge["charge_id"]),
        ("order_gid", order_gid),
        ("expected_centavos", charge and charge["amount_centavos"]),
        ("codi_qr_id", p.get("codiQrId")),
        ("tracking_key", meta.get("trackingKey")),
        ("bank_code", meta.get("bankCode")),
    ):
        if value not in (None, ""):
            payment[key] = str(value) if key in ("codi_qr_id", "tracking_key", "bank_code") else value
    txid_key = payment["transaction_id"]

    reason = None
    if txid is None or amount is None:
        reason = "MALFORMED"
        payment["amount_raw"] = str(p.get("amount"))[:64]
    elif charge is None:
        reason = "UNKNOWN_CHARGE"
    elif amount != charge["amount_centavos"]:
        reason = "AMOUNT_MISMATCH"
    elif charge["status"] in (CANCELLED, SUPERSEDED):
        reason = "LATE_PAYMENT"
    else:
        if charge["status"] == REVIEW:
            # Only a PAID_WITHOUT_WEBHOOK charge can be accepted from REVIEW; once the
            # verified webhook arrives, its codi-revisar tag no longer applies.
            payment["clears_review"] = "1"
        result = deps.store.accept_payment({**payment, "outcome": PAID}, charge["charge_id"], order_gid, now)
        if result == "duplicate":
            log("payment_duplicate", transaction_id=txid)
            return {"duplicate": True}
        if result == "accepted":
            log("payment_accepted", signature="ok", amount="ok", transaction_id=txid, charge_id=charge["charge_id"], amount_centavos=amount)
            _try_sync(deps, {**payment, "outcome": PAID})
            return {"outcome": PAID}
        payment.pop("clears_review", None)
        reason = "ALREADY_PAID" if deps.store.order_paid_by(order_gid) else "NOT_PAYABLE"

    payment.update(outcome=REVIEW, review_reason=reason)
    if not deps.store.put_payment_if_new(payment):
        log("payment_duplicate", transaction_id=txid_key)
        return {"duplicate": True}
    if charge:
        deps.store.set_charge_status(charge["charge_id"], REVIEW, (PENDING, EXPIRED), review_reason=reason)
    log("payment_review", signature="ok", reason=reason, transaction_id=txid_key, amount_centavos=amount,
        amount_raw=payment.get("amount_raw"), expected_centavos=charge and charge["amount_centavos"])
    _try_sync(deps, payment)
    return {"outcome": REVIEW, "reason": reason}


# --- Shopify sync -------------------------------------------------------------


def _try_sync(deps: Deps, payment: dict) -> None:
    try:
        sync_payment(deps, payment)
    except Exception as e:  # the reconciler retries anything left with sync_pending
        log("shopify_sync_failed", transaction_id=payment["transaction_id"], error=str(e))


def _note_line(payment: dict, label: str) -> str:
    when = datetime.fromtimestamp(payment.get("date_paid") or payment["received_at"], tz=timezone.utc).isoformat()
    if "amount_centavos" in payment:
        amount = format_mxn(payment["amount_centavos"])
    else:  # MALFORMED payload: show what pey sent, unvalidated
        amount = f"{payment.get('amount_raw', '-')} (sin validar)"
    return (
        f"[Conciliado] {label}. CoDi transactionId {payment['transaction_id']}, "
        f"monto {amount}, trackingKey {payment.get('tracking_key', '-')}, "
        f"banco {payment.get('bank_code', '-')}, fecha {when}"
    )


def _tx_marker(txid: str) -> str:
    return f"transactionId {txid}"


def _append_note(deps: Deps, order: dict, line: str, marker: str) -> None:
    note = order.get("note") or ""
    if marker in note:
        return  # already written (retry)
    deps.shopify.set_note(order["id"], f"{note}\n{line}".strip())


def sync_payment(deps: Deps, payment: dict) -> None:
    """Reflect a recorded payment in Shopify. Safe to retry."""
    txid = payment["transaction_id"]
    order = deps.shopify.get_order(payment["order_gid"]) if payment.get("order_gid") else None
    if order is None:
        deps.store.update_payment(txid, sync_pending=None, shopify_result="NO_ORDER")
        log("shopify_sync_skipped", transaction_id=txid, reason="no order")
        return

    if payment["outcome"] == PAID:
        already_ours = _tx_marker(txid) in (order.get("note") or "")
        paid_in_shopify = order.get("displayFinancialStatus") == "PAID"
        outstanding = ((order.get("totalOutstandingSet") or {}).get("shopMoney") or {}).get("amount") or "0"
        changed = bool(order.get("cancelledAt")) or (
            not already_ours and (paid_in_shopify or to_centavos(outstanding) != payment["amount_centavos"])
        )
        if changed:
            payment = {**payment, "outcome": REVIEW, "review_reason": "ORDER_CHANGED"}
            deps.store.update_payment(txid, outcome=REVIEW, review_reason="ORDER_CHANGED")
            if payment.get("charge_id"):
                deps.store.set_charge_status(payment["charge_id"], REVIEW, (PAID,), review_reason="ORDER_CHANGED")
        else:
            # Note first: it is how a retry recognizes an order we already marked paid.
            _append_note(deps, order, _note_line(payment, "Pago CoDi recibido vía pey"), _tx_marker(txid))
            if not paid_in_shopify:
                deps.shopify.mark_paid(order["id"])
            deps.shopify.add_tags(order["id"], [TAG_PAID])
            # codi-vencido is stale once paid; codi-revisar only if this payment resolved
            # a PAID_WITHOUT_WEBHOOK review (other reviews on the order must keep it).
            deps.shopify.remove_tags(order["id"], [TAG_EXPIRED] + ([TAG_REVIEW] if payment.get("clears_review") else []))
            deps.store.update_payment(txid, sync_pending=None, shopify_result="MARKED_PAID")
            log("shopify_marked_paid", order=order.get("name"), transaction_id=txid, orderMarkAsPaid="ok")
            return

    label = "Pago CoDi a revisar: " + REVIEW_LABELS.get(payment.get("review_reason"), "revisar")
    _append_note(deps, order, _note_line(payment, label), _tx_marker(txid))
    deps.shopify.add_tags(order["id"], [TAG_REVIEW])
    deps.store.update_payment(txid, sync_pending=None, shopify_result="TAGGED_REVIEW")
    log("shopify_tagged_review", order=order.get("name"), transaction_id=txid, reason=payment.get("review_reason"))


# --- reconciliation -----------------------------------------------------------


def reconcile(deps: Deps) -> dict:
    """Scheduled (every 5 min) or on demand. Never marks anything PAID."""
    now = deps.now()
    stats = {"resynced": 0, "expired": 0, "review": 0, "cancelled": 0, "errors": 0}

    for p in deps.store.payments_pending_sync():
        try:
            sync_payment(deps, p)
            stats["resynced"] += 1
        except Exception as e:
            stats["errors"] += 1
            log("reconcile_sync_failed", transaction_id=p["transaction_id"], error=str(e))

    for c in deps.store.charges_with_status(PENDING, now - 120):
        try:
            if c["kind"] == "qr" and _flag_paid_without_webhook(deps, c, now):
                stats["review"] += 1
                continue
            if deps.store.set_charge_status(c["charge_id"], EXPIRED, (PENDING,), expired_at=now):
                stats["expired"] += 1
                latest = deps.store.charges_for_order(c["order_gid"])
                if latest and latest[0]["charge_id"] == c["charge_id"] and not deps.store.order_paid_by(c["order_gid"]):
                    deps.shopify.add_tags(c["order_gid"], [TAG_EXPIRED])
                    log("charge_expired", charge_id=c["charge_id"], order=c.get("order_name"))
        except Exception as e:
            stats["errors"] += 1
            log("reconcile_expire_failed", charge_id=c["charge_id"], error=str(e))

    if deps.settings.cancel_after_minutes > 0:
        for c in deps.store.charges_with_status(EXPIRED, now - deps.settings.cancel_after_minutes * 60):
            try:
                if _maybe_cancel(deps, c, now):
                    stats["cancelled"] += 1
            except Exception as e:
                stats["errors"] += 1
                log("reconcile_cancel_failed", charge_id=c["charge_id"], error=str(e))

    log("reconcile_done", **stats)
    return stats


def _flag_paid_without_webhook(deps: Deps, c: dict, now: int) -> bool:
    """If pey lists a PAID transaction for this QR that never arrived as a verified
    webhook, send the charge to REVIEW. It is NOT marked paid."""
    txs = deps.pey.list_qr_transactions(c["codi_qr_id"])
    unseen = [t for t in txs if t.get("status") == "PAID" and t.get("id") and not deps.store.get_payment(t["id"])]
    if not unseen:
        return False
    if deps.store.set_charge_status(c["charge_id"], REVIEW, (PENDING,), review_reason="PAID_WITHOUT_WEBHOOK"):
        ids = ", ".join(t["id"] for t in unseen)
        order = deps.shopify.get_order(c["order_gid"])
        if order:
            marker = f"pey reporta la transacción {ids} sin webhook verificado"
            line = (f"[Conciliado] Pago CoDi a revisar: {marker}. "
                    f"Revisa los Webhook Logs en portal.pey.mx y reenvía el webhook; al llegar verificado, el pedido se marca pagado.")
            _append_note(deps, order, line, marker)
            deps.shopify.add_tags(order["id"], [TAG_REVIEW])
        log("charge_paid_without_webhook", charge_id=c["charge_id"], transactions=ids)
    return True


def _maybe_cancel(deps: Deps, c: dict, now: int) -> bool:
    order_gid = c["order_gid"]
    latest = deps.store.charges_for_order(order_gid)
    if not latest or latest[0]["charge_id"] != c["charge_id"] or deps.store.order_paid_by(order_gid):
        deps.store.set_charge_status(c["charge_id"], SUPERSEDED, (EXPIRED,), superseded_at=now)
        return False
    order = deps.shopify.get_order(order_gid)
    if not order or order.get("cancelledAt") or order.get("displayFinancialStatus") != "PENDING":
        deps.store.set_charge_status(c["charge_id"], SUPERSEDED, (EXPIRED,), superseded_at=now)
        return False
    # Claim the transition first so two reconciler runs can't both cancel.
    if not deps.store.set_charge_status(c["charge_id"], CANCELLED, (EXPIRED,), cancelled_at=now):
        return False
    deps.shopify.cancel_order(
        order_gid,
        f"Conciliado: sin pago CoDi {deps.settings.cancel_after_minutes} min después de vencer el cobro.",
    )
    log("order_cancelled", order=order.get("name"), charge_id=c["charge_id"])
    return True
