"""DynamoDB access. Every state change that matters is a conditional write.

Tables (names come from env, created by the CDK stack):
- charges        pk charge_id. One row per pey charge (QR or push).
                 GSIs: by_order (order_gid, created_at), by_status (status, expires_at),
                 by_pey_ref (pey_ref = codiQrId or push transactionId).
                 Also holds two kinds of sparse control rows (no GSI attributes):
                 "lease#<order_gid>" (short charge-creation lease) and
                 "paid#<order_gid>" (at most one accepted payment per order).
- payments       pk transaction_id (pey). Conditional put = transaction dedupe.
                 Sparse GSI by_sync (sync_pending, received_at) lists payments
                 whose Shopify side is not yet updated.
- webhook_events pk webhook_id. Conditional put = delivery dedupe. TTL 30 days.
"""

from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

PENDING, PAID, REVIEW, EXPIRED, CANCELLED, SUPERSEDED = (
    "PENDING", "PAID", "REVIEW", "EXPIRED", "CANCELLED", "SUPERSEDED",
)


def _plain(item: dict | None) -> dict | None:
    """DynamoDB returns Decimal for numbers; we only store integers."""
    if item is None:
        return None
    return {k: int(v) if isinstance(v, Decimal) else v for k, v in item.items()}


def _is_conditional_failure(e: ClientError) -> bool:
    return e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


class Store:
    def __init__(self, charges_table: str, payments_table: str, events_table: str, dynamodb=None):
        ddb = dynamodb or boto3.resource("dynamodb")
        self.charges = ddb.Table(charges_table)
        self.payments = ddb.Table(payments_table)
        self.events = ddb.Table(events_table)
        self._client = self.charges.meta.client

    # --- webhook events ---------------------------------------------------
    def event_seen(self, webhook_id: str) -> bool:
        return "Item" in self.events.get_item(Key={"webhook_id": webhook_id}, ConsistentRead=True)

    def record_event(self, webhook_id: str, event_type: str, now: int) -> bool:
        """Mark a webhook-id as processed. Called only AFTER processing succeeded, so a
        crash or timeout mid-way never turns pey's retry into a silent duplicate."""
        try:
            self.events.put_item(
                Item={"webhook_id": webhook_id, "type": event_type, "received_at": now, "ttl": now + 30 * 86400},
                ConditionExpression=Attr("webhook_id").not_exists(),
            )
            return True
        except ClientError as e:
            if _is_conditional_failure(e):
                return False
            raise

    # --- charges ----------------------------------------------------------
    def put_charge(self, charge: dict) -> None:
        self.charges.put_item(Item=charge, ConditionExpression=Attr("charge_id").not_exists())

    def get_charge(self, charge_id: str) -> dict | None:
        if not charge_id or charge_id.startswith(("lease#", "paid#")):
            return None
        return _plain(self.charges.get_item(Key={"charge_id": charge_id}, ConsistentRead=True).get("Item"))

    def charge_by_pey_ref(self, pey_ref: str) -> dict | None:
        res = self.charges.query(IndexName="by_pey_ref", KeyConditionExpression=Key("pey_ref").eq(pey_ref), Limit=1)
        items = res.get("Items") or []
        return self.get_charge(items[0]["charge_id"]) if items else None

    def charges_for_order(self, order_gid: str) -> list[dict]:
        """Newest first."""
        res = self.charges.query(
            IndexName="by_order",
            KeyConditionExpression=Key("order_gid").eq(order_gid),
            ScanIndexForward=False,
        )
        ids = [i["charge_id"] for i in res.get("Items") or []]
        return [c for c in (self.get_charge(i) for i in ids) if c]

    def charges_with_status(self, status: str, expires_before: int) -> list[dict]:
        res = self.charges.query(
            IndexName="by_status",
            KeyConditionExpression=Key("status").eq(status) & Key("expires_at").lt(expires_before),
        )
        return [c for c in (self.get_charge(i["charge_id"]) for i in res.get("Items") or []) if c]

    def set_charge_status(self, charge_id: str, new_status: str, from_statuses: tuple[str, ...], **extra) -> bool:
        """Conditionally move a charge between states. False if it was not in from_statuses."""
        names = {"#s": "status"}
        values = {":new": new_status}
        sets = ["#s = :new"]
        for i, (k, v) in enumerate(extra.items()):
            names[f"#e{i}"] = k
            values[f":e{i}"] = v
            sets.append(f"#e{i} = :e{i}")
        conds = []
        for i, s in enumerate(from_statuses):
            values[f":f{i}"] = s
            conds.append(f":f{i}")
        try:
            self.charges.update_item(
                Key={"charge_id": charge_id},
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression=f"attribute_exists(charge_id) AND #s IN ({', '.join(conds)})",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
            return True
        except ClientError as e:
            if _is_conditional_failure(e):
                return False
            raise

    def acquire_lease(self, order_gid: str, now: int, seconds: int = 20) -> bool:
        try:
            self.charges.put_item(
                Item={"charge_id": f"lease#{order_gid}", "lease_until": now + seconds},
                ConditionExpression=Attr("charge_id").not_exists() | Attr("lease_until").lt(now),
            )
            return True
        except ClientError as e:
            if _is_conditional_failure(e):
                return False
            raise

    def release_lease(self, order_gid: str) -> None:
        self.charges.delete_item(Key={"charge_id": f"lease#{order_gid}"})

    def order_paid_by(self, order_gid: str) -> str | None:
        item = self.charges.get_item(Key={"charge_id": f"paid#{order_gid}"}, ConsistentRead=True).get("Item")
        return item["transaction_id"] if item else None

    # --- payments ---------------------------------------------------------
    def get_payment(self, transaction_id: str) -> dict | None:
        return _plain(self.payments.get_item(Key={"transaction_id": transaction_id}, ConsistentRead=True).get("Item"))

    def accept_payment(self, payment: dict, charge_id: str, order_gid: str, now: int) -> str:
        """Atomically: record the payment, move the charge PENDING/EXPIRED -> PAID and
        take the order's single "paid" slot. A charge the reconciler sent to REVIEW
        because pey listed a payment without a webhook (PAID_WITHOUT_WEBHOOK) is also
        accepted: the verified webhook arriving late is exactly the fix.

        Returns "accepted", "duplicate" (transactionId already recorded) or
        "conflict" (charge no longer payable, or the order was already paid).
        """
        # self._client comes from the boto3 resource, so it takes plain Python values
        # (the resource layer serializes them), not {"S": ...} typed attributes.
        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self.payments.name,
                            "Item": payment,
                            "ConditionExpression": "attribute_not_exists(transaction_id)",
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.charges.name,
                            "Key": {"charge_id": charge_id},
                            "UpdateExpression": "SET #s = :paid, paid_transaction_id = :t, paid_at = :now",
                            "ConditionExpression": "attribute_exists(charge_id) AND "
                            "(#s IN (:p, :e) OR (#s = :r AND review_reason = :pw))",
                            "ExpressionAttributeNames": {"#s": "status"},
                            "ExpressionAttributeValues": {
                                ":paid": PAID,
                                ":t": payment["transaction_id"],
                                ":now": now,
                                ":p": PENDING,
                                ":e": EXPIRED,
                                ":r": REVIEW,
                                ":pw": "PAID_WITHOUT_WEBHOOK",
                            },
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.charges.name,
                            "Item": {"charge_id": f"paid#{order_gid}", "transaction_id": payment["transaction_id"]},
                            "ConditionExpression": "attribute_not_exists(charge_id)",
                        }
                    },
                ]
            )
            return "accepted"
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            codes = [r.get("Code") or "None" for r in e.response.get("CancellationReasons") or []]
            # Anything other than a failed condition (throttling, validation...) must not
            # be mistaken for a business conflict: raise so pey retries the webhook.
            if not codes or any(c not in ("None", "ConditionalCheckFailed") for c in codes):
                raise
            if codes[0] == "ConditionalCheckFailed":
                return "duplicate"
            return "conflict"

    def put_payment_if_new(self, payment: dict) -> bool:
        try:
            self.payments.put_item(Item=payment, ConditionExpression=Attr("transaction_id").not_exists())
            return True
        except ClientError as e:
            if _is_conditional_failure(e):
                return False
            raise

    def update_payment(self, transaction_id: str, **fields) -> None:
        names, values, sets, removes = {}, {}, [], []
        for i, (k, v) in enumerate(fields.items()):
            names[f"#f{i}"] = k
            if v is None:
                removes.append(f"#f{i}")
            else:
                values[f":v{i}"] = v
                sets.append(f"#f{i} = :v{i}")
        expr = ""
        if sets:
            expr += "SET " + ", ".join(sets)
        if removes:
            expr += " REMOVE " + ", ".join(removes)
        kwargs = {"Key": {"transaction_id": transaction_id}, "UpdateExpression": expr.strip(), "ExpressionAttributeNames": names}
        if values:
            kwargs["ExpressionAttributeValues"] = values
        self.payments.update_item(**kwargs)

    def payments_pending_sync(self) -> list[dict]:
        res = self.payments.query(IndexName="by_sync", KeyConditionExpression=Key("sync_pending").eq("1"))
        return [p for p in (self.get_payment(i["transaction_id"]) for i in res.get("Items") or []) if p]
