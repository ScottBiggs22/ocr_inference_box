"""Paddle pipeline backend with a fake worker process (no paddle, no network)."""
import json
import sys
import textwrap

import pytest
from PIL import Image

from src.backends.base import PageMeta
from src.backends.paddle_pipeline import PaddlePipelineBackend

TABLE = ("<table><tr><td>Date</td><td>Description</td><td>Reference</td><td>Debit</td><td>Credit</td><td>Balance</td></tr>"
         "<tr><td>02 Dec 2024</td><td>RENT</td><td>GB24120238139</td><td>1,150.00</td><td></td><td>3,541.26</td></tr></table>")


def fake_worker(tmp_path, reply):
    script = tmp_path / "w.py"
    script.write_text(textwrap.dedent(f"""
        import sys, json
        print(json.dumps({{"ready": True}}), flush=True)
        for line in sys.stdin:
            print(json.dumps({reply!r}), flush=True)
    """))
    return script


def make(tmp_path, monkeypatch, reply):
    monkeypatch.setenv("VLLM_API_KEY", "k")
    import src.backends.paddle_pipeline as pp
    w = fake_worker(tmp_path, reply)
    monkeypatch.setattr(pp, "ROOT", tmp_path)
    (tmp_path / "scripts").mkdir(exist_ok=True)
    (tmp_path / "scripts" / "paddle_worker.py").write_text(w.read_text())
    return PaddlePipelineBackend("m", "http://127.0.0.1:18000/v1", workers=1, python=type(tmp_path)(sys.executable),
                                 cache_dir=tmp_path / "cache")


def test_table_block_to_rows_and_cache(tmp_path, monkeypatch):
    b = make(tmp_path, monkeypatch, {"blocks": [{"label": "header", "bbox": [0, 0, 1, 1], "content": "BANK"},
                                                {"label": "table", "bbox": [0, 0, 1, 1], "content": TABLE}]})
    img = Image.new("RGB", (30, 30), "white")
    p = b.parse_page(img, PageMeta("d", "pdf", 2))
    assert p.error is None and p.rows[0]["kind"] == "txn" and p.rows[0]["debit_raw"] == "1,150.00"
    b.close()
    b2 = make(tmp_path, monkeypatch, {"error": "should not be called"})      # same cache dir: cache hit
    assert b2.parse_page(img, PageMeta("d", "pdf", 2)).error is None
    b2.close()


def test_worker_error_and_no_table_are_page_errors(tmp_path, monkeypatch):
    img = Image.new("RGB", (30, 30), "white")
    b = make(tmp_path / "a", monkeypatch, {"error": "boom"}) if (tmp_path / "a").mkdir() is None else None
    assert b.parse_page(img, PageMeta("d", "pdf", 1)).error == "boom"
    b.close()
    (tmp_path / "b").mkdir()
    b = make(tmp_path / "b", monkeypatch, {"blocks": [{"label": "text", "bbox": [0, 0, 1, 1], "content": "x"}]})
    assert b.parse_page(img, PageMeta("d", "pdf", 1)).error == "no transaction table found"
    b.close()


def test_refuses_remote_url(tmp_path, monkeypatch):
    monkeypatch.setenv("VLLM_API_KEY", "k")
    with pytest.raises(PermissionError):
        PaddlePipelineBackend("m", "http://203.0.113.9:8000/v1", workers=1)
