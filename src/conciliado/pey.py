"""pey API client (https://docs.pey.mx). Server-side only.

Request/response fields verified against https://docs.pey.mx/openapi.json:
- POST /codi/qr      body {amount (MXN), concept (<=40 chars), expiration (0 or >=360),
                     numRef (1-7 digits), generateImage, bankAccountId, metadata}
                     -> 201 {id, qrString, qrImage}
- POST /codi/pn      body {amount (>0), phoneNumber (10 digits), concept,
                     expiration (>=360), numRef, bankAccountId, metadata}
                     -> 200 {transactionId, codiId}
- GET /transaction/codi/qr/{id} -> {items: [{id, status PENDING|PAID, amount, ...}], nextToken}
Errors: {error: {message, type, requestId}}.
"""

import json
import re
import urllib.parse

from .http import Transport, urllib_transport
from .money import to_pesos_number

CONCEPT_MAX = 40
_NUM_REF = re.compile(r"^[0-9]{1,7}$")
_PHONE = re.compile(r"^[0-9]{10}$")


class PeyApiError(Exception):
    def __init__(self, message: str, status: int, error_type: str | None = None, request_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.error_type = error_type
        self.request_id = request_id


class PeyValidationError(ValueError):
    pass


def _validate_common(amount_centavos: int, num_ref: str, metadata: dict | None) -> None:
    if not isinstance(amount_centavos, int) or isinstance(amount_centavos, bool) or amount_centavos <= 0:
        raise PeyValidationError("amount_centavos must be a positive integer")
    if not _NUM_REF.match(num_ref):
        raise PeyValidationError("numRef must be 1 to 7 digits")
    if metadata:
        if len(metadata) > 50:
            raise PeyValidationError("metadata allows at most 50 keys")
        for k, v in metadata.items():
            if len(k) > 40:
                raise PeyValidationError(f"metadata key too long: {k}")
            if not isinstance(v, str) or len(v) > 500:
                raise PeyValidationError(f"metadata value for {k} must be a string of <=500 chars")


class PeyClient:
    def __init__(self, api_key: str, base_url: str = "https://api.pey.mx", transport: Transport = urllib_transport):
        self._api_key = api_key
        self._base = base_url.rstrip("/")
        self._transport = transport

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        status, raw = self._transport(method, self._base + path, headers, data)
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        if status < 200 or status >= 300:
            err = (parsed or {}).get("error") if isinstance(parsed, dict) else None
            err = err if isinstance(err, dict) else {}
            raise PeyApiError(
                err.get("message") or f"pey request failed ({status})",
                status,
                err.get("type"),
                err.get("requestId"),
            )
        if not isinstance(parsed, dict):
            raise PeyApiError("Malformed pey response", status)
        return parsed

    def create_qr(
        self,
        *,
        amount_centavos: int,
        concept: str,
        expiration_seconds: int,
        num_ref: str,
        metadata: dict | None = None,
        bank_account_id: str | None = None,
    ) -> dict:
        """Create a CoDi QR. Returns {"codi_qr_id", "qr_string"}."""
        _validate_common(amount_centavos, num_ref, metadata)
        if expiration_seconds != 0 and expiration_seconds < 360:
            raise PeyValidationError("expiration must be 0 or >= 360 seconds")
        body = {
            "amount": to_pesos_number(amount_centavos),
            "concept": concept[:CONCEPT_MAX],
            "expiration": expiration_seconds,
            "numRef": num_ref,
            "generateImage": False,
        }
        if metadata:
            body["metadata"] = metadata
        if bank_account_id:
            body["bankAccountId"] = bank_account_id
        data = self._call("POST", "/codi/qr", body)
        if not isinstance(data.get("id"), str) or not isinstance(data.get("qrString"), str):
            raise PeyApiError("Malformed pey /codi/qr response", 201)
        return {"codi_qr_id": data["id"], "qr_string": data["qrString"]}

    def send_push(
        self,
        *,
        amount_centavos: int,
        phone_number: str,
        concept: str,
        expiration_seconds: int,
        num_ref: str,
        metadata: dict | None = None,
        bank_account_id: str | None = None,
    ) -> dict:
        """Send a CoDi push charge. Returns {"transaction_id", "codi_id"}."""
        _validate_common(amount_centavos, num_ref, metadata)
        if not _PHONE.match(phone_number):
            raise PeyValidationError("phoneNumber must be 10 digits")
        if expiration_seconds < 360:
            raise PeyValidationError("push expiration must be >= 360 seconds")
        body = {
            "amount": to_pesos_number(amount_centavos),
            "phoneNumber": phone_number,
            "concept": concept[:CONCEPT_MAX],
            "expiration": expiration_seconds,
            "numRef": num_ref,
        }
        if metadata:
            body["metadata"] = metadata
        if bank_account_id:
            body["bankAccountId"] = bank_account_id
        data = self._call("POST", "/codi/pn", body)
        if not isinstance(data.get("transactionId"), str):
            raise PeyApiError("Malformed pey /codi/pn response", 200)
        return {"transaction_id": data["transactionId"], "codi_id": data.get("codiId")}

    def list_qr_transactions(self, codi_qr_id: str) -> list[dict]:
        """All transactions of a QR (follows nextToken). Read-only; never marks anything paid."""
        items: list[dict] = []
        next_token = None
        for _ in range(10):  # 10 pages x 20 is far beyond one order's QR
            path = f"/transaction/codi/qr/{codi_qr_id}"
            if next_token:
                path += f"?nextToken={urllib.parse.quote(next_token, safe='')}"
            data = self._call("GET", path)
            items.extend(i for i in data.get("items") or [] if isinstance(i, dict))
            next_token = data.get("nextToken")
            if not next_token:
                break
        return items
