"""pey client request/response shapes (from https://docs.pey.mx/openapi.json)."""

import json

import pytest

from conciliado.money import format_mxn, to_centavos, to_pesos_number
from conciliado.pey import PeyApiError, PeyClient, PeyValidationError


class Http:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, json.loads(body) if body else None))
        status, data = self.responses.pop(0)
        return status, json.dumps(data).encode()


QR_ARGS = dict(amount_centavos=15050, concept="Pedido #1042 en una tienda con nombre largo", expiration_seconds=600,
               num_ref="1042", metadata={"chargeId": "ch_1", "orderId": "5551234"}, bank_account_id="01BANK")


def test_create_qr_request_and_response():
    http = Http((201, {"id": "AB12CD34EF", "qrString": '{"TYP":19}', "qrImage": None}))
    res = PeyClient("key", transport=http).create_qr(**QR_ARGS)
    assert res == {"codi_qr_id": "AB12CD34EF", "qr_string": '{"TYP":19}'}
    method, url, headers, body = http.calls[0]
    assert (method, url) == ("POST", "https://api.pey.mx/codi/qr")
    assert headers["Authorization"] == "Bearer key"
    assert body == {
        "amount": 150.5,
        "concept": "Pedido #1042 en una tienda con nombre la",  # truncated to 40 chars
        "expiration": 600,
        "numRef": "1042",
        "generateImage": False,
        "metadata": {"chargeId": "ch_1", "orderId": "5551234"},
        "bankAccountId": "01BANK",
    }


def test_create_qr_error_maps_pey_error_body():
    http = Http((400, {"error": {"message": "API key does not have CoDi enabled", "type": "INVALID_STATE", "requestId": "r1"}}))
    with pytest.raises(PeyApiError) as e:
        PeyClient("key", transport=http).create_qr(**QR_ARGS)
    assert (e.value.status, e.value.error_type, e.value.request_id) == (400, "INVALID_STATE", "r1")


def test_create_qr_validation():
    c = PeyClient("key", transport=Http())
    for bad in ({"amount_centavos": 0}, {"num_ref": "12345678"}, {"expiration_seconds": 120}, {"metadata": {"k": 1}}):
        with pytest.raises(PeyValidationError):
            c.create_qr(**{**QR_ARGS, **bad})


def test_send_push_request_and_response():
    http = Http((200, {"transactionId": "01J5KXYZ", "codiId": "12345678901234567890"}))
    res = PeyClient("key", transport=http).send_push(
        amount_centavos=1, phone_number="5512345678", concept="Pedido #1", expiration_seconds=360, num_ref="1"
    )
    assert res == {"transaction_id": "01J5KXYZ", "codi_id": "12345678901234567890"}
    assert http.calls[0][1] == "https://api.pey.mx/codi/pn"
    assert http.calls[0][3] == {"amount": 0.01, "phoneNumber": "5512345678", "concept": "Pedido #1", "expiration": 360, "numRef": "1"}
    with pytest.raises(PeyValidationError):
        PeyClient("key", transport=Http()).send_push(
            amount_centavos=1, phone_number="55123", concept="x", expiration_seconds=360, num_ref="1"
        )


def test_list_qr_transactions_follows_next_token():
    http = Http((200, {"items": [{"id": "a"}], "nextToken": "t/1="}), (200, {"items": [{"id": "b"}], "nextToken": None}))
    items = PeyClient("key", transport=http).list_qr_transactions("IDC1")
    assert [i["id"] for i in items] == ["a", "b"]
    assert http.calls[1][1] == "https://api.pey.mx/transaction/codi/qr/IDC1?nextToken=t%2F1%3D"


def test_money_conversions():
    assert to_centavos(150.5) == 15050
    assert to_centavos("0.01") == 1
    assert to_centavos(0.1 + 0.2) == 30  # float noise from a JSON producer is tolerated
    assert to_pesos_number(1) == 0.01
    assert format_mxn(123456) == "$1,234.56 MXN"
    for bad in (-1, "abc", True, 1.005):
        with pytest.raises(ValueError):
            to_centavos(bad)
