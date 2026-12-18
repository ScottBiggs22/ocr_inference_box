"""Self-hosted vision-language models behind a vLLM OpenAI-compatible server.

Security posture (see docs/T4_RUNBOOK.md; adopted from bkn301-inference):
  * the server lives on an untrusted rented box and is reached through an SSH
    tunnel, so the base URL must be loopback; anything else needs an explicit
    ``allow_remote_url`` (no accidental plaintext to a public address);
  * the server's ``--api-key`` is read from an environment variable, never from
    code, argv or logs;
  * only page images and the transcription prompt are sent.

Two modes:
  * ``json``   shared prompt + JSON schema (``response_format``), like the Claude backend;
  * ``paddle`` PaddleOCR-VL task prompt ("Table Recognition:"); the returned table is
               parsed into statement rows. Header fields are not produced in this mode.

Truncation, HTTP errors and malformed output become page errors, never dropped.
Responses are cached on disk by (model, revision, mode, prompt, max_tokens, image).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from PIL import Image

from src.backends.base import Block, PageMeta, ParsedPage, rows_to_html
from src.backends.statement_schema import PROMPT, SCHEMA, rows_from_schema_json
from src.backends.table_rows import grid_to_statement_rows, parse_table_text

ROOT = Path(__file__).resolve().parents[2]
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
PADDLE_TASKS = {"ocr": "OCR:", "table": "Table Recognition:"}


def check_base_url(base_url: str, allow_remote_url: bool) -> None:
    host = urlparse(base_url).hostname or ""
    if host not in LOOPBACK and not allow_remote_url:
        raise PermissionError(
            f"Refusing non-loopback base URL {host!r}: the GPU box must be reached through an SSH tunnel. "
            "Pass --allow-remote-url only if the connection is otherwise protected.")


class VLLMBackend:
    def __init__(self, model: str, base_url: str = "http://127.0.0.1:8000/v1", mode: str = "json",
                 api_key_env: str | None = "VLLM_API_KEY", allow_remote_url: bool = False,
                 revision: str | None = None, server_config: str = "", max_tokens: int = 8192, timeout: float = 900.0,
                 task: str = "table", retries: int = 3, retry_wait: float = 10.0, cache_dir: Path | None = None, client: httpx.Client | None = None):
        if mode not in ("json", "paddle"):
            raise ValueError(f"unknown mode {mode!r}")
        check_base_url(base_url, allow_remote_url)
        key = os.environ.get(api_key_env) if api_key_env else None
        if api_key_env and not key:
            raise SystemExit(f"{api_key_env} is not set: the server is started with --api-key, export the throwaway key.")
        self.model, self.base_url, self.mode = model, base_url.rstrip("/"), mode
        self.revision, self.max_tokens, self.task, self.server_config = revision, max_tokens, task, server_config
        self.retries, self.retry_wait = retries, retry_wait
        self.name = f"vllm:{model}"
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self.client = client or httpx.Client(headers=headers, timeout=timeout)
        self.cache_dir = cache_dir or ROOT / "runs" / "_cache" / "vllm"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ helpers
    @property
    def prompt(self) -> str:
        return PROMPT if self.mode == "json" else PADDLE_TASKS[self.task]

    @staticmethod
    def _png(image: Image.Image) -> bytes:
        buf = io.BytesIO()
        image.save(buf, "PNG")
        return buf.getvalue()

    def _key(self, png: bytes) -> str:
        h = hashlib.sha256()
        for part in (self.model, self.revision or "", self.server_config, self.mode, self.prompt, str(self.max_tokens)):
            h.update(part.encode())
            h.update(b"\0")
        h.update(hashlib.sha256(png).digest())
        return h.hexdigest()

    def server_info(self) -> dict:
        """Best-effort provenance from the server (version, served models); failures are ignored."""
        info: dict = {}
        root = self.base_url.rsplit("/v1", 1)[0]
        for k, url in (("version", f"{root}/version"), ("models", f"{self.base_url}/models")):
            try:
                r = self.client.get(url, timeout=15)
                if r.status_code == 200:
                    info[k] = r.json()
            except Exception:  # noqa: BLE001
                pass
        return info

    def _payload(self, png: bytes) -> dict:
        url = "data:image/png;base64," + base64.standard_b64encode(png).decode()
        p = {"model": self.model, "max_tokens": self.max_tokens, "temperature": 0.0,
             "messages": [{"role": "user", "content": [
                 {"type": "image_url", "image_url": {"url": url}},
                 {"type": "text", "text": self.prompt}]}]}
        if self.mode == "json":
            p["response_format"] = {"type": "json_schema",
                                    "json_schema": {"name": "statement_page", "schema": SCHEMA, "strict": True}}
        return p

    def _to_page(self, text: str, meta: PageMeta, latency: float, usage: dict, cached: bool) -> ParsedPage:
        if self.mode == "json":
            try:
                data = json.loads(text)
                rows, header = rows_from_schema_json(data)
            except (json.JSONDecodeError, KeyError, TypeError) as e:
                return ParsedPage(meta.page, [], {"text": text[:500]}, latency, error=f"bad output: {e!r}", usage=usage)
        else:
            grid = parse_table_text(text)
            if not grid:
                return ParsedPage(meta.page, [], {"text": text[:500]}, latency,
                                  error="no table found in model output", usage=usage)
            rows, header = grid_to_statement_rows(grid, meta.page), {}
        blocks = [Block("table", 0, None, None, rows_to_html(rows), rows)] if rows else []
        return ParsedPage(meta.page, blocks, {"text": text, "cached": cached}, latency, header=header, usage=usage)

    # ------------------------------------------------------------------ API
    def parse_page(self, image: Image.Image, page_meta: PageMeta) -> ParsedPage:
        png = self._png(image)
        path = self.cache_dir / f"{self._key(png)}.json"
        if path.exists():
            c = json.loads(path.read_text())
            return self._to_page(c["text"], page_meta, c["latency_s"], dict(c["usage"], cached=True), True)

        t0 = time.time()
        try:
            for attempt in range(self.retries + 1):      # transport errors only (tunnel drops); never HTTP errors
                try:
                    r = self.client.post(f"{self.base_url}/chat/completions", json=self._payload(png))
                    break
                except (httpx.TransportError, httpx.RemoteProtocolError):
                    if attempt == self.retries:
                        raise
                    time.sleep(self.retry_wait)
            r.raise_for_status()
            body = r.json()
        except httpx.HTTPStatusError as e:
            return ParsedPage(page_meta.page, [], {}, time.time() - t0,
                              error=f"HTTP {e.response.status_code}: {e.response.text[:200]}")
        except (httpx.HTTPError, ValueError) as e:
            return ParsedPage(page_meta.page, [], {}, time.time() - t0, error=f"request failed: {type(e).__name__}: {e}")
        latency = time.time() - t0
        u = body.get("usage") or {}
        usage = dict(input_tokens=u.get("prompt_tokens", 0), output_tokens=u.get("completion_tokens", 0), cost_usd=0.0)
        try:
            choice = body["choices"][0]
            text = choice["message"]["content"] or ""
            finish = choice.get("finish_reason")
        except (KeyError, IndexError, TypeError):
            return ParsedPage(page_meta.page, [], {"body": str(body)[:500]}, latency, error="malformed response", usage=usage)
        if finish != "stop":
            return ParsedPage(page_meta.page, [], {"finish_reason": finish}, latency,
                              error=f"finish_reason={finish}", usage=usage)
        path.write_text(json.dumps({"text": text, "usage": usage, "latency_s": latency}))
        return self._to_page(text, page_meta, latency, usage, False)
