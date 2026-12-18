"""Client for the box-side OCR gateway (gateway/ + pipeline/ on the rented GPU).

The laptop only rasterises PDFs and parses the returned layout blocks; layout detection and
recognition run on the GPU box. Security posture:
  * base URL must be loopback (the SSH tunnel) unless allow_remote_url;
  * the gateway key comes from GATEWAY_API_KEY_FILE (a 0600 file) or GATEWAY_API_KEY, never argv;
  * the response is an allowlisted {label,bbox,content} block list; errors become page errors;
  * the on-disk cache holds page-derived text (see docs/RETENTION_AND_DATA_REGISTER.md) and is keyed
    by model, revision, server_config and the page image.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import time
from pathlib import Path

import httpx
from PIL import Image

from src.backends.base import PageMeta, ParsedPage
from src.backends.blocks import blocks_to_page
from src.backends.vllm_openai import check_base_url

ROOT = Path(__file__).resolve().parents[2]


def load_key() -> str:
    p = os.environ.get("GATEWAY_API_KEY_FILE")
    if p:
        f = Path(p)
        if f.stat().st_mode & 0o077:
            raise SystemExit(f"{p} must be mode 600")
        return f.read_text().strip()
    k = os.environ.get("GATEWAY_API_KEY", "")
    if not k:
        raise SystemExit("Set GATEWAY_API_KEY_FILE (preferred) or GATEWAY_API_KEY.")
    return k


class OCRGatewayBackend:
    def __init__(self, model: str, base_url: str, revision: str | None = None, server_config: str = "",
                 allow_remote_url: bool = False, retries: int = 3, retry_wait: float = 10.0,
                 timeout: float = 900.0, cache_dir: Path | None = None, client: httpx.Client | None = None):
        check_base_url(base_url, allow_remote_url)
        self.name, self.model, self.base_url = f"ocr-gateway:{model}", model, base_url.rstrip("/")
        self.revision, self.server_config = revision, server_config
        self.retries, self.retry_wait = retries, retry_wait
        self._key = load_key()
        self.cache_dir = cache_dir or ROOT / "runs" / "_cache" / "ocr_gateway"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.client = client or httpx.Client(timeout=timeout)

    def server_info(self) -> dict:
        try:
            r = self.client.get(f"{self.base_url}/v1/models", headers={"Authorization": f"Bearer {self._key}"}, timeout=15)
            return {"models": r.json().get("models")} if r.status_code == 200 else {}
        except Exception:  # noqa: BLE001
            return {}

    def _cache_key(self, png: bytes) -> str:
        h = hashlib.sha256("\0".join([self.model, self.revision or "", self.server_config, "gateway-v1"]).encode())
        h.update(hashlib.sha256(png).digest())
        return h.hexdigest()

    def parse_page(self, image: Image.Image, page_meta: PageMeta) -> ParsedPage:
        buf = io.BytesIO()
        image.save(buf, "PNG")
        png = buf.getvalue()
        path = self.cache_dir / f"{self._cache_key(png)}.json"
        if path.exists():
            c = json.loads(path.read_text())
            return blocks_to_page(c["blocks"], page_meta, c["latency_s"], {"cached": True, "timings_ms": c.get("timings_ms")})
        t0, last = time.time(), "unknown"
        for attempt in range(self.retries + 1):
            try:
                r = self.client.post(f"{self.base_url}/v1/ocr/page", content=png, params={"model": self.model},
                                     headers={"Authorization": f"Bearer {self._key}", "Content-Type": "image/png"})
            except httpx.TransportError as e:
                last = f"transport: {type(e).__name__}"
                if attempt < self.retries:
                    time.sleep(self.retry_wait)
                    continue
                break
            if r.status_code == 429 and attempt < self.retries:
                time.sleep(float(r.headers.get("retry-after", self.retry_wait)))
                continue
            latency = time.time() - t0
            if r.status_code != 200:
                return ParsedPage(page_meta.page, [], {}, latency, error=f"gateway HTTP {r.status_code}")
            try:
                data = r.json()
                blocks = [{"label": b["label"], "bbox": b["bbox"], "content": b["content"]} for b in data["blocks"]]
            except (ValueError, KeyError, TypeError):
                return ParsedPage(page_meta.page, [], {}, latency, error="malformed gateway response")
            path.write_text(json.dumps({"blocks": blocks, "latency_s": latency, "timings_ms": data.get("timings_ms")}))
            return blocks_to_page(blocks, page_meta, latency, {"cached": False, "timings_ms": data.get("timings_ms")})
        return ParsedPage(page_meta.page, [], {}, time.time() - t0, error=f"gateway unreachable ({last})")

    def close(self):
        self.client.close()
