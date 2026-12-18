"""Pipeline service: image bytes in, structured blocks out. Runs ON the GPU box, 127.0.0.1 only.

Layout detection runs on the GPU here (not on the user's laptop); every recognised crop goes to the
local vLLM over loopback. Page images live only in /dev/shm (tmpfs) for the duration of a request and
are removed in `finally`. No request content is logged.
"""
from __future__ import annotations

import asyncio
import hmac
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Protocol

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

TMPFS = "/dev/shm"
MAX_BYTES = 16 * 1024 * 1024


class Runner(Protocol):
    def run(self, image_path: str) -> list[dict]: ...      # -> [{"label","bbox","content"}]


class PaddleRunner:
    """PaddleOCR-VL layout pipeline with GPU layout. Version/model names come from config, not literals.

    One pipeline instance is NOT thread-safe (concurrent pages crash Paddle's layout model: measured on the
    T4), so we hold `instances` independent copies in a queue; each page takes one. Layout is ~0.13 s/page on
    the T4; the time is the recogniser decoding the table crop, so the win is overlapping pages in vLLM.
    """

    def __init__(self, *, pipeline_version: str, vllm_url: str, vllm_model: str, vllm_key: str, device: str,
                 layout_name: str | None = None, layout_dir: str | None = None, instances: int = 4):
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        from urllib.parse import urlparse
        if (urlparse(vllm_url).hostname or "") not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError("vLLM URL must be loopback")
        from paddleocr import PaddleOCRVL
        import queue
        self.instances = instances
        self._pool: queue.Queue = queue.Queue()
        for _ in range(instances):
            self._pool.put(self._make(PaddleOCRVL, pipeline_version, device, vllm_url, vllm_model, vllm_key,
                                      layout_name, layout_dir))

    @staticmethod
    def _make(PaddleOCRVL, pipeline_version, device, vllm_url, vllm_model, vllm_key, layout_name, layout_dir):
        return PaddleOCRVL(
            pipeline_version=pipeline_version, device=device, vl_rec_backend="vllm-server",
            # the layout weights come from the sha256-verified snapshot, never from paddlex's own downloader
            layout_detection_model_name=layout_name, layout_detection_model_dir=layout_dir,
            vl_rec_server_url=vllm_url, vl_rec_api_model_name=vllm_model, vl_rec_api_key=vllm_key,
            use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_chart_recognition=False, use_seal_recognition=False)

    def run(self, image_path: str) -> list[dict]:
        pipe = self._pool.get()
        try:
            res = list(pipe.predict(image_path))[0]
        finally:
            self._pool.put(pipe)
        j = res.json
        d = j.get("res", j)
        return [{"label": b["block_label"], "bbox": b["block_bbox"], "content": b["block_content"]}
                for b in d["parsing_res_list"]]


def create_app(runner: Runner, api_key: str, tmp_dir: str = TMPFS, workers: int = 1) -> FastAPI:
    if len(api_key) < 24:
        raise RuntimeError("pipeline api key too short")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    pool = ThreadPoolExecutor(max_workers=workers)      # one GPU: serialise layout; vLLM batches the crops

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.post("/parse")
    async def parse(request: Request):
        presented = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(presented.encode(), api_key.encode()):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_BYTES:
                return JSONResponse({"error": "too_large"}, status_code=413)
        suffix = ".jpg" if request.headers.get("content-type", "").startswith("image/jpeg") else ".png"
        t0 = time.time()

        def work() -> list[dict]:
            fd, path = tempfile.mkstemp(suffix=suffix, dir=tmp_dir)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                return runner.run(path)
            finally:
                Path(path).unlink(missing_ok=True)       # image never outlives the request

        try:
            blocks = await asyncio.get_running_loop().run_in_executor(pool, work)
        except Exception:  # noqa: BLE001  (message withheld: it can embed page content)
            return JSONResponse({"error": "pipeline_failed"}, status_code=500)
        total = round((time.time() - t0) * 1000)
        return {"blocks": blocks, "timings_ms": {"total": total, "layout": None, "vlm": None}}

    return app


def app_from_env() -> FastAPI:   # uvicorn pipeline.service:app_from_env --factory --host 127.0.0.1 --port 8090
    def secret(name: str) -> str:
        f = Path(os.environ[f"{name}_FILE"])
        if f.stat().st_mode & 0o077:
            raise RuntimeError(f"{f} must be mode 600")
        return f.read_text().strip()
    runner = PaddleRunner(
        pipeline_version=os.environ["PADDLE_PIPELINE_VERSION"], vllm_url=os.environ.get("VLLM_URL", "http://127.0.0.1:8000/v1"),
        vllm_model=os.environ["VLLM_MODEL_NAME"], vllm_key=secret("VLLM_API_KEY"),
        device=os.environ.get("PADDLE_DEVICE", "gpu:0"),
        layout_name=os.environ.get("LAYOUT_MODEL_NAME"), layout_dir=os.environ.get("LAYOUT_MODEL_DIR"),
        instances=int(os.environ.get("PIPELINE_INSTANCES", "4")))
    return create_app(runner, secret("PIPELINE_API_KEY"), workers=runner.instances)
