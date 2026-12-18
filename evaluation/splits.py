"""Split manifest access and the test-split guard (plan: never tune on test)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data" / "manifests" / "splits.json"
TEST_LOCK = ROOT / "data" / "manifests" / "test_scored.json"


def load_splits() -> dict[str, list[str]]:
    return json.loads(MANIFEST.read_text())["splits"]


def docs_for(split: str) -> list[str]:
    s = load_splits()
    if split == "all":
        return [d for v in s.values() for d in v]
    return s[split]


def record_test_scoring(backend: str, run_id: str) -> None:
    lock = json.loads(TEST_LOCK.read_text()) if TEST_LOCK.exists() else {}
    lock.setdefault(backend, []).append({"run": run_id, "at": datetime.now(timezone.utc).isoformat()})
    TEST_LOCK.write_text(json.dumps(lock, indent=1))
