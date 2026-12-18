# OCR PoC: dense financial documents

Question this repo answers with evidence: **which model and serving setup gives acceptable accuracy on our documents, and at what cost per page?** Deliverable: a pipeline, an evaluation harness and a results report, not a production system. Full plan: [`initial_plan.md`](initial_plan.md). Decisions and assumptions: [`docs/assumptions.md`](docs/assumptions.md).

**Status:** evaluation harness built and tested; Tesseract floor and Claude hosted baselines (Haiku 5.5, Sonnet 5.5) measured on val. Self-hosted vLLM on a rented T4 measured for PaddleOCR-VL-1.6 (full val); Qwen3-VL-4B incomplete (see `docs/T4_RESULTS.md`). Built offline (not yet run on a box): box-side authenticating gateway + GPU layout pipeline (`gateway/`, `pipeline/`, `ocr-gateway` backend); see `docs/SECURITY.md`, `docs/DOCUMENT_LIFECYCLE.md`. Next: run it on a T4 (spend approval), then PaddleOCR-VL-1.8; Qwen dropped.

## Current approach

1. **Evaluation first.** No model is tuned before it can be scored.
2. **Scope.** Primary target: GB-style bank statements. **Arabic is deferred, not dropped**: the labelled set has none (decision 2026-12-08, see assumptions). Nothing here supports any claim about Arabic accuracy.
3. **Data.** `synthetic_statements/` (gitignored): 20 fictional bank statements, each as a born-digital PDF and a simulated scan (150/200 DPI JPEG, skew, blur, noise): 158 pages, 5,865 transactions, 11 languages, 3 layouts, 6 fonts, 7 files with a labelled injected tamper. **All results are on synthetic data and are not evidence of real-world accuracy.** There is only one GB file (13 pages), so GB results are indicative only.
4. **Splits are by document** (`data/manifests/splits.json`); a scan always follows its PDF.

   | Split | Documents |
   |---|---|
   | test (frozen) | GB, IN, CA, DE, JP, NL |
   | val | AE, SG, BR, FR, SE |
   | train/dev | US, AU, ZA, NG, HK, IT, ES, MX, CH |

   Tune on val only. Scoring test requires `--confirm-test`, is recorded in `data/manifests/test_scored.json`, and membership must not change after any model has been scored on it.
5. **Hosted APIs are opt-in** (`--allow-hosted`, off by default). The data is synthetic so this is acceptable here, but the gate stays so it carries over to real documents.

## Labels (`evaluation/labels.py`)

The shipped `ground_truth.json` has document-level values only. Per-page, per-row labels are **regenerated** from the seeded generator (fonts stubbed, since the generator needs Linux font paths; `synthetic_statements/` is never modified) and written to `data/labels/` (gitignored, reproducible: `python -m evaluation.labels`). Labels describe what is **printed**, tampered values included: a tamper is an anomaly validators must flag, not a labelling error.

Row descriptions are taken from the born-digital PDF text layer (the generator truncates them using font metrics). The text layer is used only to build and verify labels, never as a scoring shortcut.

Gates, failing loudly: page count, transaction count and opening/credits/debits/closing must equal `ground_truth.json` for all 20 files; every row's date, reference, amount and balance strings must match the text layer, else the line is marked `uncertain` and excluded from scoring. Current result: 20/20 documents, 5,865 rows, 0 uncertain.

## Evaluation (`evaluation/`)

| File | Role |
|---|---|
| `labels.py` | derive and verify labels |
| `validators.py` | arithmetic/sequence checks: running balance, page continuity, summary arithmetic, totals vs summary, date order |
| `metrics.py` | row alignment, cell scoring, grid-TEDS-lite, header fields, silent errors, pooling, bootstrap |
| `run_eval.py` | run a backend over a split, score, write `runs/<run>/` |
| `report.py` | Markdown report by cut |
| `splits.py`, `gen_loader.py` | split manifest and test guard; generator loader |

Each page is scored as: header fields (page 1) + a list of rows (`kind` = opening/brought/txn/carried/closing, date, description, reference, debit, credit, balance), all **raw printed strings**. Normalisation (`src/normalize.py`) is applied only for comparison.

**Metrics.** *Numeric exact*: parsed value equals label, per debit/credit/balance cell. *Row recall/precision* after Needleman-Wunsch alignment. *Column shift*: right amount in the wrong debit/credit column. *Grid TEDS-lite*: 1 minus normalised edit distance over the table as a grid of cells (an approximation of TEDS; these statements have no merged cells). *Description CER*, *header recall/precision*. **Silent error rate** (headline risk): wrong numeric values (amounts and balances) that no validator flagged, divided by all numeric values. Two versions: *row* (flag on that row, the next row, or its page) and *doc* (any flag anywhere in the document: lenient, degenerate when any error exists). Operational: s/page, tokens, cost per 1,000 pages. Reported per document and per cut (all, GB, English, non-English, born-digital, scanned, clean, tampered), pooled, with bootstrap CIs over documents when there are at least 3.

**Oracle tamper check** (no model involved): the validators run on the labels flag the four arithmetic/sequence tampers (`balance_break`, `closing_mismatch`, `inflated_salary`, `date_out_of_order`) and raise no false positives on the 13 clean documents. They cannot see `font_substitution`, `misaligned_amount` or `metadata_inconsistent`; those need text-layer, layout or PDF-metadata checks (M3). Checked in `tests/test_labels_validators.py`.

## Backends (`src/backends/`)

One file per model implementing `ParserBackend.parse_page(image, PageMeta) -> ParsedPage` (tables as HTML plus structured rows). Only `claude.py` imports `anthropic`.

- `tesseract.py`: `eng` floor. Tuned to the synthetic layout (fixed column offsets, reference pattern), does not read headers, and splits space-grouped numbers (FR, SE) into tokens, so it is a floor for the harness, not a fair OCR benchmark.
- `vllm_openai.py`: any vLLM OpenAI-compatible server (loopback URL only, key from `VLLM_API_KEY`, transport retries, disk cache); JSON-schema mode for Qwen-style models. `paddle_pipeline.py` + `scripts/paddle_worker.py`: PaddleOCR-VL with its layout detector in a separate `.venv-paddle`; `table_rows.py` parses its HTML/OTSL. `ocr_gateway.py`: client for the box-side gateway (laptop only renders and parses). Box side: `serve/`, `gateway/`, `pipeline/`, `scripts/pack_for_box.sh`, `docs/T4_RUNBOOK.md` (section 9).
- `claude.py`: page image + transcription prompt; response constrained by a JSON schema (`output_config.format`) to raw printed strings. Models: `claude-sonnet-5-5`, `claude-haiku-5-5`. `thinking`, `temperature` and forced `tool_choice` are not sent; `output_config.effort` defaults to `low` (recorded in the manifest). A refusal or truncation is recorded as a page error, never dropped. **No server-side `fallbacks`**, so the scored model cannot silently change mid-run. Raw responses are cached under `runs/_cache/` keyed by model, effort, prompt hash and image hash, so reruns cost nothing. Prices ($/1M tokens: Sonnet 5.5 2/10, Haiku 5.5 0.10/0.50) come from a cached table dated 2026-11-03: verify before quoting.

Known risk to measure rather than assume: large images are downscaled by the API, so 8 pt statement text at 200 DPI may lose digit legibility. `--dpi` is exposed; a tiling option is not built yet.

## Running

```bash
python3.12 -m venv .venv && .venv/bin/pip install pypdfium2 Pillow numpy anthropic pydantic reportlab pytest   # Python >= 3.11; Tesseract binary for the baseline
.venv/bin/python -m evaluation.labels                            # derive + verify labels (data/labels/)
.venv/bin/python -m pytest                                       # 38 tests
.venv/bin/python -m evaluation.run_eval --backend tesseract --split val

# hosted baseline: key via env or a gitignored .env (ANTHROPIC_API_KEY=...)
.venv/bin/python -m evaluation.run_eval --backend claude:claude-haiku-5-5 --split val \
    --allow-hosted --limit-pages 3 --max-docs 2             # pilot first; prints cost estimate
.venv/bin/python -m evaluation.run_eval --backend claude:claude-sonnet-5-5 --split val --allow-hosted --yes
```

Each run writes `runs/<id>/` with per-page outputs, `manifest.json` (git SHA, versions, model, effort, DPI, prompt hash, spend), `metrics.json` and `report.md`. `--max-usd` (default 5) stops submitting pages once exceeded.

## Results so far (val split, 74 pages = 5 documents x PDF and scan; synthetic data)

| backend | numeric exact | row recall / prec. | header recall | silent errors | s/page | $/1000 pages |
|---|---|---|---|---|---|---|
| tesseract (`eng`, layout-tuned floor) | 4 to 58% by document | low recall, 100% prec. | 0 (not parsed) | see report | ~1 | 0 |
| claude-haiku-5-5, effort low | 100% (5,531 values) | 100% / 100% (1 marker line misclassified) | 97.3% | 0 | 9.9 | 1.8 |
| claude-sonnet-5-5, effort low | 100% (5,532 values) | 100% / 100% | 98.2% | 0 | 15.3 | 43.4 |
| PaddleOCR-VL-1.6 + layout pipeline, vLLM on T4 | 99.9% (5,528 values) | 99.8% / 100% (1 of 74 pages failed) | 0 (not emitted) | 0.04% | 37.6 latency at 4 workers (5.1 effective) | 0.19 GPU rental only; layout ran on laptop CPU, unpriced |
| Qwen3-VL-4B fp16, vLLM on T4 | not scored (run lost to tunnel drops) | n/a | 90.9% on a 3-page pilot | n/a | ~300 | ~7 (pilot) |

Reports: `runs/*/report.md` (gitignored; rerunning costs nothing thanks to the cache). Haiku run: $0.14; Sonnet run: $3.21. Prices are from a cached table dated 2026-11-03.

Reading these honestly:
- **The val set is saturated.** Both hosted models transcribe these clean synthetic statements perfectly, including scans, so val cannot rank them on accuracy and the silent error rate is 0 by absence of errors, not by validator strength. The comparison that matters here is cost and latency (Haiku about 24x cheaper per page). Harder data (real GB statements, harsher scans, denser layouts) is needed before any accuracy conclusion.
- The only header misses are a hyphen read for an en dash in the `period` field on scans (2 to 3 cases); this is a glyph ambiguity, not a content error. Scoring was not changed after seeing it.
- Haiku emitted one brought-forward line (SE scan, page 10) as a `txn` row; the harness counted it as a missed marker plus an extra row and the validators flagged it.
- Test split not scored.

## Limitations

- Synthetic, one document type, no Arabic, one GB file, no real documents. Real GB statements are the priority request.
- Validators receive the true locale (separators, date format); a real pipeline must infer it.
- Bounding boxes are not produced or scored yet (the generator would need to emit cell coordinates).
- `--limit-pages` pilots make document-level checks unreliable.
- Missing-row error attribution to validator flags is approximate.
