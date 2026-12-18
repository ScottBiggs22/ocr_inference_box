"""Metadata-only audit log (JSONL). Closed vocabulary; never image bytes, never extracted text."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

EVENTS = {"auth_fail", "rejected", "ok", "upstream_error", "busy"}
REASONS = {
    "ok", "missing_credential", "malformed_key", "unknown_key", "bad_secret", "revoked_key", "expired_key",
    "missing_scope", "bad_content_type", "too_large", "bad_image", "bad_dimensions", "bad_query",
    "model_not_allowed", "empty_body", "upstream_failed", "upstream_timeout", "queue_timeout",
}
FIELDS = {"keyid", "status", "latency_ms", "bytes", "width", "height", "model", "blocks", "layout_ms", "vlm_ms"}


class Audit:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch(mode=0o600)

    def write(self, event: str, reason: str, **fields) -> None:
        assert event in EVENTS and reason in REASONS, (event, reason)   # reasons are never free text
        rec = {"ts": round(time.time(), 3), "event": event, "reason": reason}
        rec.update({k: v for k, v in fields.items() if k in FIELDS and isinstance(v, (int, float, str, type(None)))})
        try:
            with self._lock, open(self.path, "a") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass            # a log failure must not fail the request (it is surfaced by the metric in ops)
        # keyid is public (not secret) but still capped
