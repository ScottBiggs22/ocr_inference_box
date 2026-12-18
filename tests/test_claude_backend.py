"""Claude backend behaviour without touching the network."""
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from src.backends.base import PageMeta
from src.backends.claude import ClaudeBackend, HEADER_KEYS, SCHEMA


def _fake_response(payload, stop="end_turn", it=1000, ot=500):
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=json.dumps(payload))],
                           usage=SimpleNamespace(input_tokens=it, output_tokens=ot))


PAYLOAD = {"header": {k: "" for k in HEADER_KEYS} | {"account_number": "62335909"},
           "rows": [{"kind": "txn", "label": "", "date": "02 Dec 2024", "description": "RENT PAYMENT",
                     "reference": "GB24120238139", "debit": "1,150.00", "credit": "", "balance": "3,541.26"}]}


def _backend(tmp_path, responses):
    b = ClaudeBackend("claude-haiku-5-5", allow_hosted=True, cache_dir=tmp_path)
    calls = []

    def create(**kw):
        calls.append(kw)
        return responses.pop(0)
    b.client = SimpleNamespace(messages=SimpleNamespace(create=create))
    return b, calls


def test_hosted_is_off_by_default():
    with pytest.raises(PermissionError):
        ClaudeBackend("claude-haiku-5-5")


def test_request_shape_parse_and_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    b, calls = _backend(tmp_path, [_fake_response(PAYLOAD)])
    img = Image.new("RGB", (50, 50), "white")
    meta = PageMeta("GB_Harrowgate_24m", "pdf", 1)
    p = b.parse_page(img, meta)
    kw = calls[0]
    assert kw["model"] == "claude-haiku-5-5"
    assert "thinking" not in kw and "temperature" not in kw and "tool_choice" not in kw
    assert kw["output_config"]["format"]["schema"] == SCHEMA and kw["output_config"]["effort"] == "low"
    assert p.error is None and p.header == {"account_number": "62335909"}
    r = p.rows[0]
    assert r["debit_raw"] == "1,150.00" and r["credit_raw"] is None and r["balance_raw"] == "3,541.26"
    assert "<table>" in p.blocks[0].html
    assert p.usage["cost_usd"] == pytest.approx((1000 * 0.10 + 500 * 0.50) / 1e6)
    # second identical call is served from cache: no API call, no cost
    p2 = b.parse_page(img, meta)
    assert len(calls) == 1 and p2.usage["cost_usd"] == 0.0 and p2.rows == p.rows


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_refusal_and_truncation_are_page_errors(tmp_path, stop):
    b, _ = _backend(tmp_path, [_fake_response(PAYLOAD, stop=stop)])
    p = b.parse_page(Image.new("RGB", (10, 10)), PageMeta("d", "pdf", 1))
    assert p.error == f"stop_reason={stop}" and p.rows == []
