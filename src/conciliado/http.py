"""Tiny stdlib HTTP transport. Tests inject a fake with the same signature."""

import urllib.error
import urllib.request
from typing import Callable

# (method, url, headers, body bytes | None) -> (status code, response body bytes)
Transport = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return res.status, res.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
