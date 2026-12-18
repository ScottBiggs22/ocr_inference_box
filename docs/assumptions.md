# Assumptions and decisions

## 2026-12-08: Arabic deferred, GB statements primary

- **Decision:** Arabic is out of scope for the initial PoC. Primary target is GB-style bank statements.
- **Why:** the supplied labelled set (`synthetic_statements/`, 20 synthetic statements) has no Arabic: no RTL, Arabic-Indic digits or mixed-script lines. The owner expected Arabic samples but is trusting the set as curated by their manager, and chose to proceed rather than block.
- **Consequence:** Arabic-specific requirements and the Nuqta backend are marked *(deferred)* in `initial_plan.md`, not deleted. No claim about Arabic accuracy can be made from any result produced now.
- **Revisit by:** generating an Arabic extension of the synthetic set, or obtaining real Arabic samples. See "Returning to Arabic" in `initial_plan.md`.

## 2026-12-08: Dataset and splits

- 20 documents (158 pages), single document type (bank statements). One GB document (13 pages), so GB results are indicative only.
- Splits are by document; scans stay with their PDF. Test: GB, IN, CA, DE, JP, NL. Val: AE, SG, BR, FR, SE. Train/dev: US, AU, ZA, NG, HK, IT, ES, MX, CH.
- Val is English-heavy to tune toward the GB target. The test set is frozen: no tuning on it, and no membership changes after a model has been scored on it.
- Per-row labels are regenerated from the seeded generator rather than hand-labelled; they are verified by balance arithmetic and the born-digital text layer.
- Results are on synthetic data and do not demonstrate real-world accuracy.

## Carried-over defaults (unchanged)

- Data stays in our environment; self-hosted models only; hosted APIs off by default.
- Assume one 24 GB GPU; record actual hardware in the report.

## 2026-12-08: Evaluation harness decisions

- **Hosted baseline models:** Claude Sonnet 5.5 and Haiku 5.5 (user choice: cheaper pair). No Opus run, so there is no accuracy ceiling yet. Prices are from a cached table dated 2026-11-03: verify before quoting costs.
- **No server-side `fallbacks`** on Claude calls: they could swap the scored model mid-run. Refusals and truncations are counted as page failures.
- **Effort `low`** by default for transcription (cost); recorded in each run manifest and a knob (`--effort`).
- **Hosted use on synthetic data** is allowed with `--allow-hosted`; the gate stays so the habit carries to real documents.
- **Description labels** come from the born-digital text layer (generator truncates by font metrics); numbers, dates and references come from the seeded generator and are cross-checked against that text layer.
- **Labels describe what is printed**, tampered values included.
- **Silent error** has a strict (row-level) and lenient (document-level) form; the lenient one is degenerate once any error exists in a document.
- **Tesseract baseline** is layout-tuned and skips headers; it is a harness floor, not an OCR benchmark.
- **Environment:** Python 3.12 venv (system Python is 3.9); pypdfium2 for rendering (not thread-safe, so rendering is serialised).

## 2026-12-14: T4 self-hosted decisions
- Target: rented Tesla T4 (vast.ai), vLLM v0.35.0 (CUDA 13.2), fp16. Booted without needing an older tag. Models pinned by revision and sha256 in `serve/models.lock.json`; box holds no data, repo or `.env`.
- PaddleOCR-VL runs without `--trust-remote-code` (it breaks on vLLM 0.35 and is a risk anyway). Whole-page table prompting failed; the layout pipeline is the scored configuration. Its layout model is downloaded by paddlex and is not checksum-pinned (known gap). The server runs with `--trust-request-mm-kwargs` (needed by the pipeline; acceptable only behind tunnel plus API key).
- Transaction-table selection (keep only table blocks that contain reference-bearing rows) was added after seeing val output; no test data was used.
- Paddle cost = GPU rental from wall clock at 4 workers; excludes the laptop-CPU layout stage, setup and idle time. Not comparable to hosted API prices without that caveat.
- Qwen3-VL-4B scores discarded (connection errors); retry planned.

## 2026-12-18: GPU-side stack, security and lifecycle decisions

- **Layout moves to the box GPU.** The laptop CPU ran PP-DocLayoutV3 and was the bottleneck while the T4 idled; it also made timings depend on the user's machine. New architecture: laptop renders/parses/scores, box runs gateway -> pipeline (layout on GPU) -> vLLM. Per-stage timings are returned so cost per 1000 pages covers the whole pipeline. Not yet run on a box (see `docs/PROCESS_LOG.md`).
- **Correction:** the earlier statement that pages never leave the laptop was inaccurate (layout crops of transaction tables already went to the box). The trust boundary is unchanged; the payload becomes the whole page.
- **Gateway on the box, modelled on `bkn301-qvac-inference/gateway`.** Closes that repo's recorded gaps that apply here (mandatory pepper, streaming size cap, failed-auth audit, no docs routes/readyz leak, atomic 0600 key store). JWT/mTLS/edge deferred (user decision: add with the inference boxes once the baseline exists).
- **Layout weights are now pinned** (sha256) alongside the recognizer; PaddleOCR-VL-1.8 and PP-DocLayoutV4 are locked (Apache-2.0 per HF metadata at pin time) but unbenchmarked. 1.8 notes: the new layout model cannot be separated from the new recognizer through the official pipeline, so the comparison is 1.6 pipeline vs 1.8 pipeline.
- **Eval caveat (user is building a less degenerate set):** all current documents share near-identical layouts, so the 99.9% is an upper bound and the parser's positional-column and reference-regex heuristics are tuned to them.
- Documents: `docs/SECURITY.md`, `docs/DOCUMENT_LIFECYCLE.md`, `docs/RETENTION_AND_DATA_REGISTER.md`, `docs/PROCESS_LOG.md`, `scripts/purge_local.sh`.
