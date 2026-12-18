"""Full-stack canary: client -> gateway -> pipeline service (-> fake runner) in-process.

A unique string is planted in the *page content the runner returns* and in the request; afterwards it must
appear only in the HTTP response, never in the audit log, application logs, or on the (tmpfs) directory.
"""
import io
import json
import logging

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from gateway.config import Settings
from gateway.keys import KeyStore
from gateway.main import create_app
from gateway.upstream import PipelineClient
from pipeline.service import create_app as create_pipeline

CANARY = "CANARY-5d2e-IBAN-GB29NWBK60161331926819"


class Runner:
    def run(self, path):
        return [{"label": "table", "bbox": [0, 0, 1, 1], "content": CANARY}]


def test_canary_only_in_response(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    shm = tmp_path / "shm"
    shm.mkdir()
    pipe_app = create_pipeline(Runner(), "p" * 30, tmp_dir=str(shm))
    pc = PipelineClient("http://pipeline", "p" * 30, 5, 30)
    # route the gateway's upstream client straight into the pipeline ASGI app (no sockets)
    pc._c = httpx.AsyncClient(transport=httpx.ASGITransport(app=pipe_app), base_url="http://pipeline",
                              headers={"Authorization": "Bearer " + "p" * 30})
    s = Settings(pepper="x" * 40, key_store_path=tmp_path / "keys.json", audit_log_path=tmp_path / "audit.jsonl",
                 pipeline_key="p" * 30, max_pixels=1_000_000)
    ks = KeyStore(s.key_store_path, s.pepper)
    key = ks.mint()
    c = TestClient(create_app(s, upstream=pc, keystore=ks))
    b = io.BytesIO()
    Image.new("RGB", (200, 300), "white").save(b, "PNG")
    r = c.post("/v1/ocr/page", content=b.getvalue(), headers={"Authorization": f"Bearer {key}", "Content-Type": "image/png"})
    assert r.status_code == 200 and r.json()["blocks"][0]["content"] == CANARY      # it IS the product
    assert CANARY not in (tmp_path / "audit.jsonl").read_text()
    assert CANARY not in caplog.text
    assert list(shm.iterdir()) == []                                                 # nothing left on "tmpfs"
    assert all(set(json.loads(x)) <= {"ts", "event", "reason", "keyid", "status", "latency_ms", "bytes", "width",
                                      "height", "model", "blocks", "layout_ms", "vlm_ms"}
               for x in (tmp_path / "audit.jsonl").read_text().splitlines())


def test_upstream_failure_is_generic(tmp_path):
    s = Settings(pepper="x" * 40, key_store_path=tmp_path / "keys.json", audit_log_path=tmp_path / "audit.jsonl",
                 pipeline_key="p" * 30)
    ks = KeyStore(s.key_store_path, s.pepper)
    key = ks.mint()
    pc = PipelineClient("http://127.0.0.1:1", "p" * 30, 0.2, 0.5)       # nothing listens
    c = TestClient(create_app(s, upstream=pc, keystore=ks))
    b = io.BytesIO()
    Image.new("RGB", (200, 300), "white").save(b, "PNG")
    r = c.post("/v1/ocr/page", content=b.getvalue(), headers={"Authorization": f"Bearer {key}", "Content-Type": "image/png"})
    assert r.status_code == 502 and r.json() == {"error": "upstream_error"}
