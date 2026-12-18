"""Run a backend over a split and score it.

    python -m evaluation.run_eval --backend tesseract --split val
    python -m evaluation.run_eval --backend claude:claude-haiku-5-5 --split val --allow-hosted --limit-pages 3

Hosted backends need --allow-hosted and ANTHROPIC_API_KEY (env or a gitignored .env).
The test split needs --confirm-test and is recorded in data/manifests/test_scored.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from evaluation import metrics as M
from evaluation import splits
from evaluation.labels import SYN, load_labels
from src.backends.base import PageMeta
from src.render import render_page

ROOT = Path(__file__).resolve().parents[1]
# rough per-page token use for the pre-run estimate only (measured values replace it in the report)
EST_IN, EST_OUT = 2200, 3000


def load_dotenv(path: Path = ROOT / ".env") -> None:
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


# every backend spec that talks to our own GPU box: gets client concurrency from --workers and GPU-hour costing
SELFHOSTED_PREFIXES = ("vllm:", "paddle-pipeline:", "ocr-gateway:")


def git_info() -> dict:
    def run(*a):
        return subprocess.run(["git", *a], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    return {"sha": run("rev-parse", "HEAD"), "dirty": bool(run("status", "--porcelain"))}


def make_backend(spec: str, args):
    if spec == "tesseract":
        from src.backends.tesseract import TesseractBackend
        return TesseractBackend()
    if spec.startswith("claude:"):
        from src.backends.claude import ClaudeBackend
        if not os.environ.get("ANTHROPIC_API_KEY") and args.allow_hosted:
            raise SystemExit("ANTHROPIC_API_KEY is not set (export it or put it in a gitignored .env).")
        return ClaudeBackend(spec.split(":", 1)[1], effort=args.effort, allow_hosted=args.allow_hosted)
    if spec.startswith("paddle-pipeline:"):
        from src.backends.paddle_pipeline import PaddlePipelineBackend
        return PaddlePipelineBackend(spec.split(":", 1)[1], base_url=args.base_url, workers=args.workers,
                                     revision=args.model_revision, server_config=args.server_config,
                                     allow_remote_url=args.allow_remote_url)
    if spec.startswith("ocr-gateway:"):
        from src.backends.ocr_gateway import OCRGatewayBackend
        return OCRGatewayBackend(spec.split(":", 1)[1], base_url=args.base_url, revision=args.model_revision,
                                 server_config=args.server_config, allow_remote_url=args.allow_remote_url)
    if spec.startswith("vllm:"):
        from src.backends.vllm_openai import VLLMBackend
        model = spec.split(":", 1)[1]
        mode = args.vllm_mode if args.vllm_mode != "auto" else ("paddle" if "paddleocr" in model.lower() else "json")
        return VLLMBackend(model, base_url=args.base_url, mode=mode, allow_remote_url=args.allow_remote_url,
                           revision=args.model_revision, server_config=args.server_config)
    raise SystemExit(f"unknown backend {spec!r}")


def pdf_path(lab: dict, variant: str) -> Path:
    return SYN / ("pdf" if variant == "pdf" else "scanned") / (lab["file"] if variant == "pdf" else lab["scanned_file"])


def cut_filters(labs: dict[str, dict]):
    tampered = lambda s: labs[s.doc]["tamper"]["type"] != "none"
    return {
        "all": lambda s: True,
        "GB (primary)": lambda s: s.doc.startswith("GB_"),
        "English": lambda s: labs[s.doc]["language"] == "en",
        "non-English": lambda s: labs[s.doc]["language"] != "en",
        "born-digital": lambda s: s.variant == "pdf",
        "scanned": lambda s: s.variant == "scan",
        "clean": lambda s: not tampered(s),
        "tampered": tampered,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", required=True)
    ap.add_argument("--split", default="val", choices=["train", "val", "test", "all"])
    ap.add_argument("--docs", nargs="*", help="override: explicit document names")
    ap.add_argument("--variants", default="pdf,scan")
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--limit-pages", type=int, help="only the first N pages of each document (pilot; doc-level flags then unreliable)")
    ap.add_argument("--max-docs", type=int)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--effort", default="low", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--allow-hosted", action="store_true", help="permit hosted API calls (off by default)")
    ap.add_argument("--max-usd", type=float, default=5.0, help="stop submitting pages once this much has been spent")
    ap.add_argument("--yes", action="store_true", help="skip the cost confirmation")
    ap.add_argument("--confirm-test", action="store_true", help="required to score the frozen test split")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000/v1", help="vllm: OpenAI-compatible URL; ocr-gateway: gateway root e.g. http://127.0.0.1:18080 (SSH tunnel; loopback only)")
    ap.add_argument("--allow-remote-url", action="store_true", help="vllm: permit a non-loopback base URL")
    ap.add_argument("--vllm-mode", default="auto", choices=["auto", "json", "paddle"])
    ap.add_argument("--model-revision", help="vllm: pinned model revision, recorded and part of the cache key")
    ap.add_argument("--server-config", default="", help="vllm: free-text server settings that change outputs (e.g. max_pixels=2822400); part of the cache key and manifest")
    ap.add_argument("--gpu-hourly-usd", type=float, help="vllm: GPU rental $/hour, to estimate $ per 1,000 pages from wall clock")
    ap.add_argument("--provenance-file", type=Path, help="vllm: box provenance (verify_box output, image digest, flags) to embed in the manifest")
    ap.add_argument("--out", type=Path, default=ROOT / "runs")
    a = ap.parse_args(argv)
    load_dotenv()

    if a.split == "test" and not a.confirm_test and not a.docs:
        raise SystemExit("Refusing to score the frozen test split without --confirm-test (plan: never tune on test).")
    hosted = a.backend.startswith("claude:")
    selfhosted = a.backend.startswith(SELFHOSTED_PREFIXES)
    docs = a.docs or splits.docs_for(a.split)
    if a.max_docs:
        docs = docs[: a.max_docs]
    variants = a.variants.split(",")
    labs = {d: load_labels(d) for d in docs}
    n_pages = {d: min(labs[d]["pages_total"], a.limit_pages or 10**9) for d in docs}
    total_pages = sum(n_pages.values()) * len(variants)

    backend = make_backend(a.backend, a)
    if hosted:
        from src.backends.claude import PRICES
        pi, po = PRICES.get(a.backend.split(":", 1)[1], (0, 0))
        est = total_pages * (EST_IN * pi + EST_OUT * po) / 1e6
        print(f"{total_pages} pages -> estimated cost ~${est:.2f} (rough; cached pages are free; cap ${a.max_usd:.2f})")
        if est > 0.5 and not a.yes:
            raise SystemExit("Estimated cost above $0.50: re-run with --yes to confirm.")

    slug = a.backend.replace(":", "_").replace("/", "_")
    run_id = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}_{slug}_{a.split}"
    run_dir = a.out / run_id
    (run_dir / "pages").mkdir(parents=True)
    if a.split == "test":
        splits.record_test_scoring(a.backend, run_id)

    spent = [0.0]
    lock = threading.Lock()
    stop = threading.Event()

    def do_page(doc, variant, pn):
        if stop.is_set():
            return doc, variant, pn, {"header": {}, "rows": [], "error": "skipped: spend cap reached", "latency_s": 0.0, "usage": {}}
        img = render_page(pdf_path(labs[doc], variant), pn - 1, a.dpi)
        pp = backend.parse_page(img, PageMeta(doc, variant, pn, a.dpi, labs[doc]["language"]))
        d = {"page": pn, "header": pp.header, "rows": pp.rows, "error": pp.error, "latency_s": pp.latency_s,
             "usage": pp.usage, "raw": pp.raw}
        with lock:
            spent[0] += pp.usage.get("cost_usd", 0.0)
            if hosted and spent[0] > a.max_usd:
                stop.set()
        out = run_dir / "pages" / doc / variant
        out.mkdir(parents=True, exist_ok=True)
        (out / f"p{pn:03d}.json").write_text(json.dumps(d, ensure_ascii=False, default=str))
        return doc, variant, pn, d

    jobs = [(d, v, pn) for d in docs for v in variants for pn in range(1, n_pages[d] + 1)]
    t0 = time.time()
    results: dict[tuple, dict] = {}
    with ThreadPoolExecutor(max_workers=a.workers if (hosted or selfhosted) else 2) as ex:
        for i, (doc, variant, pn, d) in enumerate(ex.map(lambda j: do_page(*j), jobs), 1):
            results.setdefault((doc, variant), {})[pn] = d
            if i % 10 == 0 or i == len(jobs):
                print(f"  {i}/{len(jobs)} pages  ${spent[0]:.3f}  {time.time() - t0:.0f}s", flush=True)
    wall = time.time() - t0

    if selfhosted and a.gpu_hourly_usd:
        # GPU rental only, from wall clock at this concurrency: cost per page = hourly * wall / pages
        per_page = a.gpu_hourly_usd * wall / 3600 / max(1, len(jobs))
        for preds in results.values():
            for d in preds.values():
                d["usage"] = dict(d.get("usage") or {}, cost_usd=per_page)

    scores = []
    for (doc, variant), preds in sorted(results.items()):
        lab = dict(labs[doc])
        if a.limit_pages:
            lab["pages"] = lab["pages"][: a.limit_pages]
        scores.append(M.score_doc(lab, preds, doc, variant))

    cuts = {}
    for name, f in cut_filters(labs).items():
        sub = [s for s in scores if f(s)]
        if sub:
            cuts[name] = {"n_docs": len({s.doc for s in sub}), "metrics": M.pool(sub),
                          "ci": {k: M.bootstrap_ci(sub, k) for k in ("numeric_exact", "silent_error_rate_doc")}}
    metrics = {"cuts": cuts, "per_doc": [s.to_dict() | {"summary": M.pool([s])} for s in scores]}
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=1, default=str))

    import anthropic, pypdfium2  # noqa: E401  (versions only; the backends own the real imports)
    manifest = {
        "run_id": run_id, "backend": a.backend, "split": a.split, "docs": docs, "variants": variants,
        "dpi": a.dpi, "limit_pages": a.limit_pages, "effort": a.effort if hosted else None,
        "prompt_sha": __import__("src.backends.claude", fromlist=["PROMPT_SHA"]).PROMPT_SHA if hosted else None,
        "git": git_info(), "python": sys.version.split()[0], "platform": platform.platform(), "machine": platform.machine(),
        "anthropic": anthropic.__version__, "pypdfium2": pypdfium2.version.PYPDFIUM_INFO.version if hasattr(pypdfium2.version.PYPDFIUM_INFO, "version") else str(pypdfium2.version.PYPDFIUM_INFO),
        "tesseract": backend.version() if hasattr(backend, "version") else None,
        "pages": total_pages, "wall_s": round(wall, 1), "spent_usd": round(spent[0], 4), "spend_cap_hit": stop.is_set(),
        "finished": datetime.now(timezone.utc).isoformat(),
        "price_note": "prices from claude-api skill cache 2026-11-03; verify" if hosted else None,
    }
    if selfhosted:
        prov = a.provenance_file.read_text() if a.provenance_file and a.provenance_file.exists() else None
        manifest.update({
            "base_url": a.base_url, "vllm_mode": getattr(backend, "mode", "pipeline"), "model_revision": a.model_revision, "server_config": a.server_config,
            "server": backend.server_info(), "gpu_hourly_usd": a.gpu_hourly_usd, "workers": a.workers,
            "cost_note": "GPU rental only, from wall clock at this concurrency; excludes idle time, setup and storage",
            "provenance_sha256": hashlib.sha256(prov.encode()).hexdigest() if prov else None,
            "provenance": prov[:20000] if prov else None,
        })
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=1))
    from evaluation.report import render_report
    md = render_report(run_dir)
    (run_dir / "report.md").write_text(md)
    print(md)
    print(f"\nrun: {run_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
