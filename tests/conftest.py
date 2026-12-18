import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pytest


@pytest.fixture(scope="session")
def labels():
    from evaluation.labels import derive_all
    return {d["doc"]: d for d in derive_all(out=ROOT / "data" / "labels")}


def preds_from_labels(lab, mutate=None):
    """Oracle predictions: exactly the labels (optionally mutated per page)."""
    out = {}
    for p in lab["pages"]:
        rows = [dict(r) for r in p["lines"]]
        hdr = dict(p["header"])
        if mutate:
            rows, hdr = mutate(p["page"], rows, hdr)
        out[p["page"]] = {"header": hdr, "rows": rows, "error": None, "latency_s": 0.1, "usage": {}}
    return out
