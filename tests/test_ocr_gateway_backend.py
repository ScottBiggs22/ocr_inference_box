"""Laptop-side gateway client against a mock transport: loopback guard, key handling, errors, cache."""
import json

import httpx
import pytest
from PIL import Image

from src.backends.base import PageMeta
from src.backends.ocr_gateway import OCRGatewayBackend

TABLE = ("<table><tr><td>Date</td><td>Description</td><td>Reference</td><td>Debit</td><td>Credit</td><td>Balance</td></tr>"
         "<tr><td>02 Dec 2024</td><td>RENT</td><td>GB24120238139</td><td>1,150.00</td><td></td><td>3,541.26</td></tr></table>")
META = PageMeta("d", "pdf", 1)
IMG = Image.new("RGB", (100, 100), "white")


def backend(tmp_path, monkeypatch, handler, **kw):
    monkeypatch.setenv("GATEWAY_API_KEY", "bkn_ocr_x")
    monkeypatch.delenv("GATEWAY_API_KEY_FILE", raising=False)
    return OCRGatewayBackend("paddleocr-vl", "http://127.0.0.1:18080", cache_dir=tmp_path / "c", retry_wait=0,
                             client=httpx.Client(transport=httpx.MockTransport(handler)), **kw)


def ok(request):
    assert request.headers["authorization"] == "Bearer bkn_ocr_x"
    return httpx.Response(200, json={"blocks": [{"label": "table", "bbox": [0, 0, 1, 1], "content": TABLE}],
                                     "timings_ms": {"total": 9}})


def test_rows_and_cache(tmp_path, monkeypatch):
    n = []
    b = backend(tmp_path, monkeypatch, lambda r: (n.append(1), ok(r))[1])
    p = b.parse_page(IMG, META)
    assert p.error is None and p.rows[0]["reference"] == "GB24120238139"
    b.parse_page(IMG, META)
    assert len(n) == 1                                  # second call served from cache


def test_refuses_remote_url(tmp_path, monkeypatch):
    monkeypatch.setenv("GATEWAY_API_KEY", "k")
    with pytest.raises(PermissionError):
        OCRGatewayBackend("m", "http://203.0.113.5:8080", cache_dir=tmp_path)


def test_key_file_must_be_0600(tmp_path, monkeypatch):
    f = tmp_path / "key"
    f.write_text("k")
    f.chmod(0o644)
    monkeypatch.setenv("GATEWAY_API_KEY_FILE", str(f))
    with pytest.raises(SystemExit):
        OCRGatewayBackend("m", "http://127.0.0.1:1", cache_dir=tmp_path)


@pytest.mark.parametrize("resp,msg", [(httpx.Response(401, json={"error": "unauthorized"}), "HTTP 401"),
                                      (httpx.Response(502, json={}), "HTTP 502"),
                                      (httpx.Response(200, json={"nope": 1}), "malformed")])
def test_errors_become_page_errors_and_are_not_cached(tmp_path, monkeypatch, resp, msg):
    b = backend(tmp_path, monkeypatch, lambda r: resp)
    p = b.parse_page(IMG, META)
    assert msg in p.error and not list((tmp_path / "c").iterdir())


def test_transport_errors_retry_then_report(tmp_path, monkeypatch):
    calls = []

    def boom(request):
        calls.append(1)
        raise httpx.ConnectError("down")
    p = backend(tmp_path, monkeypatch, boom).parse_page(IMG, META)
    assert "unreachable" in p.error and len(calls) == 4


def test_429_retries(tmp_path, monkeypatch):
    seq = [httpx.Response(429, headers={"retry-after": "0"}), None]

    def h(request):
        r = seq.pop(0)
        return r if r else ok(request)
    assert backend(tmp_path, monkeypatch, h).parse_page(IMG, META).error is None
