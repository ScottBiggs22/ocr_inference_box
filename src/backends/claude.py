"""Hosted baseline: Claude vision via the Anthropic API.

The only module that imports ``anthropic``. Hosted use is opt-in: the caller
must pass ``allow_hosted=True`` (run_eval exposes ``--allow-hosted``) and the
API key comes from the environment, never from code or logs.

Responses are constrained to a JSON schema of *raw printed strings* (the model
must not normalise or recompute), cached on disk by (model, effort, prompt,
image hash) so reruns do not re-bill. No server-side ``fallbacks`` are used on
purpose: they could swap the scored model mid-run and contaminate the baseline.
A refusal or truncation is recorded as a page error, never dropped.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import time
from pathlib import Path

from PIL import Image

from src.backends.base import Block, PageMeta, ParsedPage, rows_to_html

# $ per 1M tokens (input, output). From the claude-api skill's cached table dated 2026-11-03: verify before quoting.
PRICES = {"claude-sonnet-5-5": (2.00, 10.00), "claude-haiku-5-5": (0.10, 0.50), "claude-opus-5-5": (4.00, 20.00)}

from src.backends.statement_schema import HEADER_KEYS, PROMPT, PROMPT_SHA, SCHEMA, rows_from_schema_json  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


class ClaudeBackend:
    def __init__(self, model: str, effort: str = "low", allow_hosted: bool = False,
                 cache_dir: Path | None = None, max_tokens: int = 16000):
        if not allow_hosted:
            raise PermissionError("Hosted API use is off by default: pass --allow-hosted (and set ANTHROPIC_API_KEY).")
        import anthropic  # local import: keeps the dependency out of every other code path
        self._anthropic = anthropic
        self.client = anthropic.Anthropic(max_retries=4)   # reads ANTHROPIC_API_KEY from the environment
        self.model, self.effort, self.max_tokens = model, effort, max_tokens
        self.name = f"claude:{model}"
        self.cache_dir = cache_dir or ROOT / "runs" / "_cache" / "claude"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _png(image: Image.Image) -> bytes:
        buf = io.BytesIO()
        image.save(buf, "PNG")
        return buf.getvalue()

    def _key(self, png: bytes) -> str:
        h = hashlib.sha256()
        for part in (self.model, self.effort, PROMPT_SHA, str(self.max_tokens)):
            h.update(part.encode())
        h.update(hashlib.sha256(png).digest())
        return h.hexdigest()

    def cost(self, usage: dict) -> float:
        pi, po = PRICES.get(self.model, (0.0, 0.0))
        return (usage.get("input_tokens", 0) * pi + usage.get("output_tokens", 0) * po) / 1e6

    def _to_page(self, data: dict, meta: PageMeta, latency: float, usage: dict, cached: bool) -> ParsedPage:
        rows, header = rows_from_schema_json(data)
        blocks = [Block("table", 0, None, None, rows_to_html(rows), rows)] if rows else []
        return ParsedPage(meta.page, blocks, {"response": data, "cached": cached}, latency,
                          header=header, usage=usage)

    # ------------------------------------------------------------------ API
    def parse_page(self, image: Image.Image, page_meta: PageMeta) -> ParsedPage:
        png = self._png(image)
        key = self._key(png)
        path = self.cache_dir / f"{key}.json"
        if path.exists():
            c = json.loads(path.read_text())
            usage = dict(c["usage"], cost_usd=0.0, cached=True)     # a cache hit costs nothing now
            return self._to_page(c["data"], page_meta, c["latency_s"], usage, True)

        t0 = time.time()
        a = self._anthropic
        try:
            resp = self.client.messages.create(
                model=self.model, max_tokens=self.max_tokens,
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                 "data": base64.standard_b64encode(png).decode()}},
                    {"type": "text", "text": PROMPT}]}])
        except a.APIStatusError as e:
            return ParsedPage(page_meta.page, [], {}, time.time() - t0, error=f"API {e.status_code}: {e.message[:200]}")
        except a.APIConnectionError as e:
            return ParsedPage(page_meta.page, [], {}, time.time() - t0, error=f"connection: {e}")
        latency = time.time() - t0
        usage = dict(input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens)
        usage["cost_usd"] = self.cost(usage)
        if resp.stop_reason != "end_turn":
            return ParsedPage(page_meta.page, [], {"stop_reason": resp.stop_reason}, latency,
                              error=f"stop_reason={resp.stop_reason}", usage=usage)
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            return ParsedPage(page_meta.page, [], {"text": text[:500]}, latency, error=f"bad JSON: {e}", usage=usage)
        path.write_text(json.dumps({"data": data, "usage": usage, "latency_s": latency}))
        return self._to_page(data, page_meta, latency, usage, False)
