# OCR PoC Plan: Dense Financial Documents (Arabic + English)

## Goal

Build a proof of concept that extracts text, tables and structured fields from dense financial documents, with a large share in Arabic. The PoC must answer one question with evidence: **which model and serving setup gives acceptable accuracy on our documents, and at what cost per page?**

The deliverable is a working pipeline, an evaluation harness and a results report, not a production system.

## Scope change (2026-12-08): Arabic deferred, GB statements primary

The labelled set supplied (`synthetic_statements/`, 20 synthetic bank statements, 158 pages) contains **no Arabic**. Arabic is **deferred, not dropped**: sections marked *(deferred)* below stay in the plan but are out of scope until Arabic samples exist. The primary target is now **GB-style bank statements** (English, A4, `GBP`, `dd Mon yyyy` dates). We trust the set was curated by the project owner; revisit by generating an Arabic extension (see "Returning to Arabic"). Rationale is logged in `docs/assumptions.md`.

## Decisions already made

- **Serving:** start with vLLM (OpenAI-compatible server). QVAC (Tether's local AI SDK) is a possible later target, not a PoC dependency.
- **Model access is behind one interface**, so swapping models or serving stacks is cheap.
- **Tables are emitted as HTML**, not Markdown (keeps merged cells and multi-level headers).
- **Every extracted value keeps provenance:** page number and bounding box.
- **Evaluation is built first**, before any model is tuned.

## Open questions (do not block on these; make a default and record it)

1. Document types in scope (bank statements, annual reports, invoices, loan packages)?
2. Share of scanned vs born-digital pages? Any handwriting?
3. Can data leave our environment? **Default: no. Self-hosted models only; hosted APIs are an optional baseline behind a flag, off by default.**
4. GPU model and VRAM, expected volume, latency target? **Default: assume one 24 GB GPU; record actual hardware in the report.**
5. Is QVAC preferred for on-device privacy or for other reasons? (If privacy, self-hosted vLLM already satisfies it.)

If the user has not answered by the time a step needs one, use the default and note it in `docs/assumptions.md`.

## Architecture

```
PDF/image
  -> 1. Triage (per page): text layer usable? -> direct extraction | else OCR
  -> 2. Render + clean (200 DPI default; deskew, rotate)
  -> 3. Layout + table parse (model-backed, behind ParserBackend interface)
  -> 4. Field extraction into JSON schema (separate step, separate model allowed)
  -> 5. Validation (arithmetic checks, text-layer cross-check)
  -> 6. Output: JSON + HTML tables + provenance; failures flagged for review
```

### Core interface (keep stable)

```python
class ParserBackend(Protocol):
    name: str
    def parse_page(self, image: PIL.Image.Image, page_meta: PageMeta) -> ParsedPage: ...

@dataclass
class ParsedPage:
    page: int
    blocks: list[Block]        # type: text|table|heading|footnote|figure; bbox; reading_order; text/html
    raw: dict                  # backend raw output, kept for debugging
    latency_s: float
```

Backends are plain classes under `src/backends/`. Adding a model means adding one file. Nothing else may import a model library directly.

## Candidate models

Verify each model's license, weights availability and current vLLM support before building a backend. Skip and record any that fail.

| Role | Candidate | Notes |
|---|---|---|
| Primary general parser | PaddleOCR-VL-1.6 (0.9B) | Documented vLLM recipe. Arabic is listed among supported languages. Use with its layout model; run vLLM and PaddleOCR in **separate virtualenvs** (dependency conflicts). |
| Arabic specialist *(deferred)* | Nuqta OCR (0.89B, 4.75B) | Out of the first bake-off. Published results are self-reported; verify weights and license exist before relying on it. Outputs Markdown with HTML tables. |
| General VLM baseline | Qwen-family VLM (Qwen3-VL class) | Useful for semantic structure and as a sanity baseline. |
| Optional challengers | TeleOCR, MinerU, Chandra OCR 2, LightOnOCR-3, Granite-Docling | Only if time allows. Check licenses (Chandra is modified OpenRAIL-M). |
| Hosted baseline | Claude Sonnet 5.5 and Haiku 5.5 (Anthropic API, vision + JSON schema); optionally LlamaParse, Mistral OCR, cloud OCR | **Off by default** (`--allow-hosted`); only if data rules permit. Claude backend implemented in `src/backends/claude.py`; first runs on the synthetic val split. No Opus ceiling run yet. |

Leaderboard scores (e.g. OmniDocBench) are too close to decide anything and are mostly English/Chinese. Do not select a model from them.

### vLLM notes (PaddleOCR-VL)

- Serve with `--trust-remote-code`, `--no-enable-prefix-caching`, `--mm-processor-cache-gb 0`, `--max-num-batched-tokens 16384` (per the vLLM recipe; confirm against the current recipe page).
- If the client errors with "model does not exist", add `--served-model-name`.
- Pin the vLLM version and record it in the report.

## Repository layout

```
ocr-poc/
  plan.md
  README.md
  pyproject.toml
  docs/assumptions.md
  data/
    raw/            # input documents (gitignored)
    labels/         # ground-truth JSON, one per page
    manifests/      # splits: ar, en, mixed; born-digital vs scanned
  src/
    triage.py       # text-layer detection per page
    render.py       # PDF -> image, DPI, deskew
    backends/       # one file per model, implements ParserBackend
    extract.py      # schema-constrained field extraction
    validate.py     # arithmetic and cross-check rules
    normalize.py    # numbers, digits, currency, scale
    pipeline.py
  evaluation/       # (renamed from eval/) labels, validators, metrics, run_eval, report; see README
  serve/            # vLLM launch scripts, one per model, with pinned versions
  tests/
```

## Output format requirements

- **Tables:** HTML with `rowspan`/`colspan` preserved.
- **Fields:** schema-constrained JSON (use vLLM structured outputs where the backend supports it; otherwise validate with pydantic and retry once).
- **Provenance:** every value has `page` and `bbox`.
- **Numbers:** store `raw` (exact string as seen) and `value` (normalized), plus `currency`, `period`, and `scale` (e.g. "in thousands") as separate fields.
- **Nulls:** distinguish blank, dash and zero. Never coerce a missing value to 0.

## Financial-document failure modes to handle explicitly

- Negatives as parentheses or trailing minus signs.
- Locale-specific decimal and thousands separators.
- Arabic-Indic digits (٠١٢٣٤٥٦٧٨٩) vs Western digits: normalize to one form, keep `raw`.
- Tables that continue across pages without repeated headers.
- Footnote markers fused onto numbers.
- Values shifted into the wrong row or column.
- VLM hallucination: plausible but wrong digits, skipped or repeated rows.

### Arabic-specific requirements *(deferred: no Arabic data yet)*

- **Right-to-left tables:** verify column order. A parser tuned on left-to-right pages can silently reverse columns. Add dedicated test cases.
- **Reading order** for RTL pages and mixed-direction text.
- **Mixed scripts:** Arabic text with Latin names, ISINs, Western digits on the same line.
- **Text layers:** do not trust PDF text layers on Arabic pages without testing; they are often reversed or disconnected. Triage must compare the text layer against OCR on a sample before trusting it.
- **Normalization for evaluation only:** diacritics (tashkeel), letter-form variants (alef/yeh/teh marbuta variants). Report CER both with and without normalization.

## Validation rules (cheap, run on every extraction)

- Subtotals sum to totals.
- Assets = liabilities + equity (balance sheets).
- Opening balance + transactions = closing balance (statements).
- Where a text layer exists and was verified, digits match the text layer.
- Any failed check marks the value `needs_review`; it is never silently dropped.

## Evaluation (build first)

### Dataset

**Current set:** `synthetic_statements/` (gitignored): 20 fictional bank statements, each as a born-digital PDF and a simulated scan (150/200 DPI JPEG, ±1.2° skew, blur, noise). 158 pages, 5,865 transactions, 11 languages (none Arabic), 3 layouts, 6 font families, Letter and A4. 7 files carry a labelled injected tamper (`tamper_type`, `tamper_row`). Single document type; **GB is one file (13 pages)**.

**Labels:**
- Shipped labels are document-level only (`ground_truth.json`: balances, totals, period, account, tamper). No cell, HTML or bbox labels.
- Per-row labels (date, description, reference, debit/credit, balance) are **regenerated programmatically** from the seeded generator (`generate_statements.py`, `SEED=301`), not hand-labelled. Check every regenerated file: opening + sum(transactions) must equal the labelled closing balance (tampered files excepted, by design), and rows must match the text layer of the born-digital PDF.
- Bboxes: extend the generator to emit cell coordinates as it renders. The generator needs Linux font paths, reportlab, Pillow, numpy and `pdftoppm`; set up a compatible environment (or Docker image) in M0.
- Uncertain labels are marked `uncertain` and excluded from scoring.

**Splits are by document, never by page** (pages in a statement share layout, font and account). A scan always sits in the same split as its PDF. Primary target GB gets its own reporting line; other English files are proxies.

| Split | Files | Notes |
|---|---|---|
| **Test** (6, frozen, never tuned on) | GB, IN, CA, DE, JP, NL | GB primary; IN lakh grouping; CA Letter + misaligned amount; DE comma decimal; JP CJK; NL small. Tampers: balance_break, font_substitution, misaligned_amount |
| **Val** (5) | AE, SG, BR, FR, SE | English-heavy for tuning toward the GB target. Tampers: inflated_salary, closing_mismatch, date_out_of_order |
| **Train/dev** (9) | US, AU, ZA, NG, HK, IT, ES, MX, CH | Development and error analysis. Tamper: metadata_inconsistent (ZA) |

Reporting cuts: GB alone, English-all, non-English, born-digital vs scanned, tampered vs clean. With 6 test documents, report per-document scores and bootstrap confidence intervals, not a single average. GB alone is one document: treat it as indicative, not conclusive.

**Still needed:** real (non-synthetic) GB statements. Synthetic data validates the pipeline and validators, not real-world accuracy; the report must say so.

### Returning to Arabic

When Arabic data is available: add an Arabic language pack to the generator (Naskh/Kufi fonts, RTL layouts, Arabic-Indic digits, column-order reversal, mixed Latin/Arabic lines, parentheses negatives, annual-report tables with merged headers), emit row and bbox labels, add `ara` to the Tesseract baseline, add Nuqta to the bake-off, activate the *(deferred)* requirements, and create new Arabic splits without touching the frozen English test set.

### Metrics

- Exact match on numeric values.
- Table accuracy at cell level and structure level (TEDS or equivalent).
- Field-level precision and recall.
- Character error rate on text blocks (Arabic: with and without normalization).
- **Silent error rate:** wrong values that pass all validation checks. This is the headline risk metric.
- Operational: seconds per page, estimated cost per 1,000 pages, peak GPU memory.

### Public benchmarks (sanity only)

KITAB-Bench for Arabic OCR. It skews toward books, handwriting and literary text, and is not a substitute for our own financial set. No Arabic financial-table benchmark was found; do not assume one exists.

## Milestones

**M0: Setup (day 1)**
- Repo skeleton, modern Python (>=3.11; the machine has 3.9) with pdfium or poppler, Pillow, reportlab, numpy; pinned environments; `serve/` scripts; a smoke test that sends one page to a vLLM-served model.
- Commit `data/manifests/splits.json` encoding the split above (document-level; scans follow their PDF).
- Done when: one sample page returns a `ParsedPage` end to end, and the generator reproduces `ground_truth.json` byte-for-byte (or differences are explained).

**M1: Evaluation harness (days 1-3)** *(built 2026-12-08; Claude baseline runs pending an API key)*
- Regenerate per-row labels (and bbox labels, once the generator emits them) from the seeded generator; verify with the balance-arithmetic check and the born-digital text layer.
- Metrics, `run_eval.py`, report generator. Cuts: GB, English, non-English, digital vs scanned, clean vs tampered.
- Done when: eval on a trivial baseline (Tesseract `eng`) produces the full report on val; test stays untouched.

**M2: Model bake-off (days 3-6)**
- Backends for PaddleOCR-VL-1.6 and one general VLM (Qwen3-VL class); Nuqta deferred with Arabic. Tune on val only; run test once at the end.
- Done when: comparison table per cut with all metrics, including silent error rate.

**M3: Pipeline hardening (days 6-9)**
- Triage, normalization (GB, plus other locale formats present: lakh grouping, `'`/space/`.` separators, zero-decimal JPY), validation rules, field extraction, cross-page table stitching (running balance carried across pages).
- Map each of the 7 tamper types to a validator or an explicit "not detectable by this pipeline" note: balance_break, closing_mismatch, inflated_salary and date_out_of_order are arithmetic/sequence checks; font_substitution and misaligned_amount need text-layer or layout checks; metadata_inconsistent needs PDF metadata inspection.
- Done when: silent error rate measured and reduced versus M2 raw output, with per-tamper catch/miss results.

**M4: Report and QVAC check (days 9-10)**
- Written recommendation: model, settings, expected accuracy and cost, known failure modes.
- QVAC feasibility, in parallel and time-boxed (see below).

## QVAC feasibility check (time-boxed, non-blocking)

What is known: QVAC's SDK lists OCR via a GGML/ONNX-based addon, and the only public example uses an `OCR_LATIN` model for receipts (line-level recognition, no table or layout parsing). It also has a llama.cpp-based multimodal path.

What is **not** known, and must be tested:
1. Does any Arabic-capable OCR model load in `@qvac/sdk`?
2. Can a document VLM in GGUF form run through its multimodal path, and does it produce usable table output?
3. Throughput on target hardware versus vLLM.

Deliverable: a short `docs/qvac.md` with yes/no per question, evidence, and a recommendation. Do not let this delay M2-M3. If QVAC cannot run the winning model, record it and move on.

## Acceptance criteria for the PoC

- Reproducible: one command runs the full evaluation from a clean checkout.
- A per-cut results table (GB / English / non-English; born-digital / scanned; clean / tampered), per-document with confidence intervals. Arabic cuts are added when Arabic data exists.
- The report states that results are on synthetic statements and are not evidence of real-world accuracy.
- Silent error rate reported for each model.
- A clear recommendation with the accuracy, latency and cost numbers behind it.
- Every claim in the report about a model (license, language support, scores) links to a source or is marked unverified.

## Rules for the coding agent

- Do not pick a model from leaderboard claims; measure on our labeled set.
- Do not send documents to external services unless the user has explicitly enabled the hosted-baseline flag.
- Do not invent ground truth. If a label is uncertain, mark it `uncertain` and exclude it from scoring.
- Record versions (vLLM, model revisions, DPI, prompts) with every evaluation run.
- When an assumption is needed, write it in `docs/assumptions.md` and keep going; ask the user only for decisions that are expensive to reverse.
- Ask the user for sample documents early. Without a real labeled set, nothing here can be validated. Real GB statements are the priority request; Arabic samples are a later request.
- Never tune on the Test split. Do not change split membership once any model has been scored on test.
- Do not regenerate or edit `synthetic_statements/`; derive labels into `data/labels/`.

## Progress 2026-12-14
- M0/M2 (self-hosted): vLLM 0.35.0 runs on a rented T4; PaddleOCR-VL-1.6 layout pipeline scored on full val (99.9% numeric, 0.04% silent, ~$0.19/1000 pages GPU rental, layout on CPU unpriced). Qwen3-VL-4B booted but has no valid score yet. Details: `docs/T4_RESULTS.md`. Test split untouched.
