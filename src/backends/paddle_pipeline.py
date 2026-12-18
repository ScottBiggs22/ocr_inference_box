"""PaddleOCR-VL with its layout detector (PP-DocLayoutV3), the designed way to run it.

Whole-page "Table Recognition:" prompting was tried first and fails on these statements (drops or
duplicates columns), so layout regions are detected locally and only the crops go to the vLLM server.
Needs a SEPARATE venv (.venv-paddle: paddlepaddle + paddleocr[doc-parser]) because its dependencies
conflict with ours; a pool of worker subprocesses (scripts/paddle_worker.py) holds the pipeline.
The layout model is downloaded by paddlex on first use and is NOT checksum-pinned (documented gap).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import queue
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image

from src.backends.base import PageMeta, ParsedPage
from src.backends.blocks import blocks_to_page
from src.backends.vllm_openai import check_base_url

ROOT = Path(__file__).resolve().parents[2]


class PaddlePipelineBackend:
    def __init__(self, model: str, base_url: str, workers: int = 4, revision: str | None = None,
                 server_config: str = "", allow_remote_url: bool = False, python: Path | None = None,
                 cache_dir: Path | None = None):
        check_base_url(base_url, allow_remote_url)
        self.name, self.model, self.base_url = f"paddle-pipeline:{model}", model, base_url
        self.revision, self.server_config = revision, server_config
        self.python = python or ROOT / ".venv-paddle" / "bin" / "python"
        if not self.python.exists():
            raise SystemExit(f"{self.python} missing: create it (see docs/T4_RUNBOOK.md, 'Paddle pipeline venv').")
        if not os.environ.get("VLLM_API_KEY"):
            raise SystemExit("VLLM_API_KEY is not set.")
        self.cache_dir = cache_dir or ROOT / "runs" / "_cache" / "paddle_pipeline"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._pool: queue.Queue = queue.Queue()
        for _ in range(workers):
            self._pool.put(self._spawn())

    def _spawn(self) -> subprocess.Popen:
        p = subprocess.Popen([str(self.python), str(ROOT / "scripts" / "paddle_worker.py"), self.base_url, self.model],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             env=dict(os.environ))
        ready = json.loads(p.stdout.readline() or "{}")
        if not ready.get("ready"):
            raise SystemExit("paddle worker failed to start")
        return p

    def server_info(self) -> dict:
        import httpx
        root = self.base_url.rsplit("/v1", 1)[0]
        info = {}
        try:
            info["version"] = httpx.get(f"{root}/version", timeout=15).json()
        except Exception:  # noqa: BLE001
            pass
        return info

    def _key(self, png: bytes) -> str:
        h = hashlib.sha256("\0".join([self.model, self.revision or "", self.server_config, "pipeline-v1.6"]).encode())
        h.update(hashlib.sha256(png).digest())
        return h.hexdigest()

    def _to_page(self, blocks: list[dict], meta: PageMeta, latency: float, cached: bool) -> ParsedPage:
        return blocks_to_page(blocks, meta, latency, {"cached": cached})

    def parse_page(self, image: Image.Image, page_meta: PageMeta) -> ParsedPage:
        buf = io.BytesIO()
        image.save(buf, "PNG")
        png = buf.getvalue()
        path = self.cache_dir / f"{self._key(png)}.json"
        if path.exists():
            c = json.loads(path.read_text())
            return self._to_page(c["blocks"], page_meta, c["latency_s"], True)
        worker = self._pool.get()
        t0 = time.time()
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                f.write(png)
            try:
                worker.stdin.write(json.dumps({"png": f.name}) + "\n")
                worker.stdin.flush()
                reply = json.loads(worker.stdout.readline() or '{"error": "worker died"}')
            finally:
                os.unlink(f.name)
        finally:
            if worker.poll() is not None:                 # died: replace so the pool does not shrink
                worker = self._spawn()
            self._pool.put(worker)
        latency = time.time() - t0
        if "error" in reply:
            return ParsedPage(page_meta.page, [], {}, latency, error=reply["error"])
        path.write_text(json.dumps({"blocks": reply["blocks"], "latency_s": latency}))
        return self._to_page(reply["blocks"], page_meta, latency, False)

    def close(self):
        while not self._pool.empty():
            p = self._pool.get()
            p.terminate()
