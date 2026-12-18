"""vLLM backend against a fake OpenAI-compatible server (no network, no GPU)."""
import json

import httpx
import pytest
from PIL import Image

from src.backends.base import PageMeta
from src.backends.statement_schema import HEADER_KEYS, SCHEMA
from src.backends.vllm_openai import VLLMBackend, check_base_url

PAYLOAD = {"header": {k: "" for k in HEADER_KEYS} | {"account_number": "62335909"},
           "rows": [{"kind": "txn", "label": "", "date": "02 Dec 2024", "description": "RENT PAYMENT",
                     "reference": "GB24120238139", "debit": "1,150.00", "credit": "", "balance": "3,541.26"}]}
TABLE = ("<table><tr><td>02 Dec 2024</td><td>RENT PAYMENT</td><td>GB24120238139</td><td>1,150.00</td>"
         "<td></td><td>3,541.26</td></tr></table>")


def _resp(content, finish="stop"):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 4000, "completion_tokens": 300}}


def _backend(tmp_path, handler, **kw):
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)
    client = httpx.Client(transport=httpx.MockTransport(wrapped), headers={"Authorization": "Bearer test-key"})
    b = VLLMBackend("Qwen/Qwen3-VL-4B-Instruct", api_key_env=None, cache_dir=tmp_path, client=client, **kw)
    return b, seen


IMG = Image.new("RGB", (40, 40), "white")
META = PageMeta("GB_Harrowgate_24m", "pdf", 2)


def test_json_mode_request_and_parse_and_cache(tmp_path):
    b, seen = _backend(tmp_path, lambda r: httpx.Response(200, json=_resp(json.dumps(PAYLOAD))), revision="abc")
    p = b.parse_page(IMG, META)
    body = json.loads(seen[0].content)
    assert seen[0].url.path.endswith("/chat/completions")
    assert body["temperature"] == 0.0 and body["model"] == "Qwen/Qwen3-VL-4B-Instruct"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    img = body["messages"][0]["content"][0]["image_url"]["url"]
    assert img.startswith("data:image/png;base64,")
    assert p.error is None and p.header == {"account_number": "62335909"}
    assert p.rows[0]["debit_raw"] == "1,150.00" and p.usage["input_tokens"] == 4000
    p2 = b.parse_page(IMG, META)                      # cache hit: no second request
    assert len(seen) == 1 and p2.rows == p.rows and p2.usage["cached"] is True


def test_paddle_mode_parses_table(tmp_path):
    b, seen = _backend(tmp_path, lambda r: httpx.Response(200, json=_resp(TABLE)), mode="paddle")
    p = b.parse_page(IMG, META)
    body = json.loads(seen[0].content)
    assert body["messages"][0]["content"][1]["text"] == "Table Recognition:" and "response_format" not in body
    assert p.error is None and p.rows[0]["reference"] == "GB24120238139" and p.header == {}


def test_paddle_mode_without_table_is_an_error(tmp_path):
    b, _ = _backend(tmp_path, lambda r: httpx.Response(200, json=_resp("just words")), mode="paddle")
    assert "no table" in b.parse_page(IMG, META).error


@pytest.mark.parametrize("finish", ["length", "abort"])
def test_truncation_is_a_page_error(tmp_path, finish):
    b, _ = _backend(tmp_path, lambda r: httpx.Response(200, json=_resp("{", finish)))
    p = b.parse_page(IMG, META)
    assert p.error == f"finish_reason={finish}" and p.rows == []


def test_http_and_json_errors_are_page_errors(tmp_path):
    b, _ = _backend(tmp_path, lambda r: httpx.Response(401, text="bad key"))
    assert b.parse_page(IMG, META).error.startswith("HTTP 401")
    b2, _ = _backend(tmp_path / "x", lambda r: httpx.Response(200, json=_resp("not json")))
    assert b2.parse_page(IMG, META).error.startswith("bad output")
    b3, _ = _backend(tmp_path / "y", lambda r: httpx.Response(200, json={"oops": 1}))
    assert b3.parse_page(IMG, META).error == "malformed response"


def test_loopback_guard():
    check_base_url("http://127.0.0.1:8000/v1", False)
    check_base_url("http://localhost:9000/v1", False)
    with pytest.raises(PermissionError):
        check_base_url("http://203.0.113.9:8000/v1", False)
    check_base_url("http://203.0.113.9:8000/v1", True)


def test_missing_key_env_fails_clearly(monkeypatch):
    monkeypatch.delenv("VLLM_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="VLLM_API_KEY"):
        VLLMBackend("m")


def test_key_is_sent_but_never_stored(tmp_path, monkeypatch):
    monkeypatch.setenv("VLLM_API_KEY", "super-secret-throwaway")
    b = VLLMBackend("m", cache_dir=tmp_path, client=None)
    assert b.client.headers["Authorization"] == "Bearer super-secret-throwaway"
    assert "super-secret-throwaway" not in json.dumps(b._payload(b"x"))


def test_transport_errors_are_retried_but_http_errors_are_not(tmp_path):
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectError("tunnel down")
        return httpx.Response(200, json=_resp(json.dumps(PAYLOAD)))
    b, _ = _backend(tmp_path, flaky, retry_wait=0)
    assert b.parse_page(IMG, META).error is None and calls["n"] == 3
    n = {"c": 0}

    def always_401(request):
        n["c"] += 1
        return httpx.Response(401, text="no")
    b2, _ = _backend(tmp_path / "z", always_401, retry_wait=0)
    assert b2.parse_page(IMG, META).error.startswith("HTTP 401") and n["c"] == 1
