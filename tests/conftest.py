"""Test fixtures. Fakes here exist only in the test suite; the product has no mock path."""

import base64
import json
import os

import boto3
import pytest
from moto import mock_aws

from conciliado.config import Secrets, Settings
from conciliado.service import Deps
from conciliado.store import Store
from conciliado.webhook_verify import sign

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

WEBHOOK_SECRET = "whsec_" + base64.b64encode(b"test-only-webhook-key").decode()
NOW = 1_800_000_000
ORDER_GID = "gid://shopify/Order/5551234"


def create_tables(ddb) -> None:
    """Same keys and indexes as infra/stack.py."""
    ddb.create_table(
        TableName="charges",
        BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "charge_id", "KeyType": "HASH"}],
        AttributeDefinitions=[
            {"AttributeName": "charge_id", "AttributeType": "S"},
            {"AttributeName": "order_gid", "AttributeType": "S"},
            {"AttributeName": "created_at", "AttributeType": "N"},
            {"AttributeName": "status", "AttributeType": "S"},
            {"AttributeName": "expires_at", "AttributeType": "N"},
            {"AttributeName": "pey_ref", "AttributeType": "S"},
        ],
        GlobalSecondaryIndexes=[
            {"IndexName": "by_order", "Projection": {"ProjectionType": "KEYS_ONLY"},
             "KeySchema": [{"AttributeName": "order_gid", "KeyType": "HASH"}, {"AttributeName": "created_at", "KeyType": "RANGE"}]},
            {"IndexName": "by_status", "Projection": {"ProjectionType": "KEYS_ONLY"},
             "KeySchema": [{"AttributeName": "status", "KeyType": "HASH"}, {"AttributeName": "expires_at", "KeyType": "RANGE"}]},
            {"IndexName": "by_pey_ref", "Projection": {"ProjectionType": "KEYS_ONLY"},
             "KeySchema": [{"AttributeName": "pey_ref", "KeyType": "HASH"}]},
        ],
    )
    ddb.create_table(
        TableName="payments",
        BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "transaction_id", "KeyType": "HASH"}],
        AttributeDefinitions=[
            {"AttributeName": "transaction_id", "AttributeType": "S"},
            {"AttributeName": "sync_pending", "AttributeType": "S"},
            {"AttributeName": "received_at", "AttributeType": "N"},
        ],
        GlobalSecondaryIndexes=[
            {"IndexName": "by_sync", "Projection": {"ProjectionType": "KEYS_ONLY"},
             "KeySchema": [{"AttributeName": "sync_pending", "KeyType": "HASH"}, {"AttributeName": "received_at", "KeyType": "RANGE"}]},
        ],
    )
    ddb.create_table(
        TableName="events",
        BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "webhook_id", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "webhook_id", "AttributeType": "S"}],
    )


class FakePey:
    def __init__(self):
        self.qr_calls, self.push_calls = [], []
        self.transactions: dict[str, list] = {}
        self._n = 0

    def create_qr(self, **kw):
        self._n += 1
        self.qr_calls.append(kw)
        return {"codi_qr_id": f"IDC{self._n}", "qr_string": f'{{"TYP":19,"IDC":"IDC{self._n}"}}'}

    def send_push(self, **kw):
        self._n += 1
        self.push_calls.append(kw)
        return {"transaction_id": f"01PUSHTX{self._n}", "codi_id": "12345678901234567890"}

    def list_qr_transactions(self, codi_qr_id):
        return self.transactions.get(codi_qr_id, [])


def make_order(**over):
    order = {
        "id": ORDER_GID,
        "name": "#1042",
        "number": 1042,
        "email": "Compradora@Example.com",
        "phone": "+52 55 1234 5678",
        "note": None,
        "tags": [],
        "createdAt": "2027-01-15T07:30:00Z",  # NOW - 30 min
        "cancelledAt": None,
        "test": False,
        "displayFinancialStatus": "PENDING",
        "canMarkAsPaid": True,
        "paymentGatewayNames": ["CoDi (paga desde tu app bancaria)"],
        "currencyCode": "MXN",
        "totalOutstandingSet": {"shopMoney": {"amount": "150.50", "currencyCode": "MXN"}},
        "shopName": "Café de Prueba",
    }
    order.update(over)
    return order


class FakeShopify:
    def __init__(self, order=None):
        self.orders = {o["id"]: o for o in [order or make_order()]}
        self.marked, self.tags, self.untags, self.cancelled = [], [], [], []
        self.fail_next = 0

    def _maybe_fail(self):
        if self.fail_next:
            self.fail_next -= 1
            from conciliado.shopify import ShopifyError
            raise ShopifyError("simulated Shopify outage (test)")

    def get_order(self, gid):
        self._maybe_fail()
        o = self.orders.get(gid)
        return dict(o) if o else None

    def find_order_by_number(self, number):
        return next((dict(o) for o in self.orders.values() if o["number"] == number), None)

    def mark_paid(self, gid):
        self._maybe_fail()
        self.marked.append(gid)
        self.orders[gid]["displayFinancialStatus"] = "PAID"
        self.orders[gid]["totalOutstandingSet"] = {"shopMoney": {"amount": "0.0", "currencyCode": "MXN"}}

    def add_tags(self, gid, tags):
        self._maybe_fail()
        self.tags.append((gid, tuple(tags)))

    def remove_tags(self, gid, tags):
        self._maybe_fail()
        self.untags.append((gid, tuple(tags)))

    def set_note(self, gid, note):
        self._maybe_fail()
        self.orders[gid]["note"] = note

    def cancel_order(self, gid, staff_note):
        self.cancelled.append(gid)
        self.orders[gid]["cancelledAt"] = "2027-01-15T09:00:00Z"


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def aws():
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        create_tables(ddb)
        yield ddb


@pytest.fixture
def deps(aws):
    settings = Settings(
        charges_table="charges", payments_table="payments", events_table="events",
        secret_id="test", shopify_shop="cafe-de-prueba", push_enabled=True,
        cancel_after_minutes=60,  # the product default is 0 (off); tests exercise the feature
    )
    secrets = Secrets(
        pey_api_key="test-key", pey_webhook_secret=WEBHOOK_SECRET, pey_bank_account_id="01TESTBANKACCOUNT",
        shopify_client_id="test-client-id", shopify_client_secret="test-client-secret",
        status_token_secret="test-status-secret",
    )
    return Deps(
        settings=settings, secrets=secrets,
        store=Store("charges", "payments", "events", dynamodb=aws),
        pey=FakePey(), shopify=FakeShopify(), clock=Clock(),
    )


def signed(payload: dict, msg_id: str = "msg_1", ts: int = NOW, secret: str = WEBHOOK_SECRET) -> tuple[str, dict]:
    """Build a body + Standard Webhooks headers exactly as pey would send them."""
    body = json.dumps(payload)
    return body, {
        "webhook-id": msg_id,
        "webhook-timestamp": str(ts),
        "webhook-signature": f"v1,{sign(body, secret, msg_id, ts)}",
    }


def qr_paid_payload(charge: dict, amount=None, txid="01TXPAID0001", **over) -> dict:
    """Shape copied from https://docs.pey.mx/docs/webhooks/codi/qr/ (example payload)."""
    p = {
        "amount": amount if amount is not None else charge["amount_centavos"] / 100,
        "apiKeyId": "01M3QMMR6X9CBVDY1SF3G8QWNW",
        "bankAccountId": "01TESTBANKACCOUNT",
        "codiQrId": charge.get("codi_qr_id", "IDC_UNKNOWN"),
        "concept": "Pedido #1042",
        "datePaid": NOW,
        "metadata": {
            "clabe": "000000000000000000",
            "bankCode": 40012,
            "accountType": 40,
            "description": "Pedido #1042",
            "trackingKey": "0192191042",
            "externalMetadata": {"chargeId": charge["charge_id"], "orderId": "5551234", "orderName": "#1042"},
        },
        "numRef": "1042",
        "transactionId": txid,
        "type": "codi.qr.payment_received",
    }
    p.update(over)
    return p
