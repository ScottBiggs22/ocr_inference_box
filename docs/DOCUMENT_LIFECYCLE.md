# Document lifecycle: what happens to a statement page, end to end

Purpose: let a compliance or security assessor follow one bank-statement page from source to destruction
without reading code. Tags: **[IMPLEMENTED]** (in code, with the named test), **[UNVERIFIED]** (designed,
not yet observed on a real box), **[NOT DONE]**, **[DESIGN ONLY]**. Status as of 2026-12-18: the stack was
built and tested offline; **no box session has run the gateway stack yet**, so box-side rows are
[UNVERIFIED] until `docs/PROCESS_LOG.md` records a session whose checks passed.

Data today is synthetic. The controls are built for real statements and treated as if the data were real.

## Data-flow

```
 source PDF/scan            LAPTOP (trusted)                      TUNNEL          RENTED GPU BOX (untrusted)
 data/ or ----> render PNG (pypdfium2) ----> ocr-gateway client --ssh -L--> gateway --> pipeline --> vLLM
 synthetic_statements/     in memory only     runs/_cache (text)  loopback   127.0.0.1    127.0.0.1    127.0.0.1
                           parse blocks->rows  runs/<run>/ (rows)  only       :8080        :8090        :8000
                           score, report                                      validate     tmpfs image  recognizer
                                                                              audit(meta)  GPU layout   (no cache)
```

## Stage table

| # | Stage | Where | Form of the data | Who/what can access it | Stored where, how long | Protection | Logged | Destroyed by | Evidence |
|---|---|---|---|---|---|---|---|---|---|
| 1 | Source | laptop | PDF / scanned PDF | operator | `data/`, `synthetic_statements/` (gitignored); retention = operator's policy | disk permissions; never in git, never packed | n/a | operator | `.gitignore`; `tests/test_box_scripts.py::test_pack_*` |
| 2 | Render | laptop | PNG bitmap | harness process | memory only | n/a | no | process exit | `src/render.py` (no write) |
| 3 | Client cache | laptop | **page-derived text** (layout blocks) keyed by sha256(page) | operator, anything running as the user | `runs/_cache/ocr_gateway/*.json` until purged | local disk perms; gitignored | no | `scripts/purge_local.sh --yes` | `tests/test_ocr_gateway_backend.py`; [NOT DONE] encryption at rest |
| 4 | Transit | laptop -> box | PNG in HTTP body | tunnel endpoints only; box operator terminates it | none | SSH tunnel (throwaway ed25519 key), loopback-only URLs enforced client-side; `Authorization: Bearer` key | no | n/a | `tests/test_ocr_gateway_backend.py::test_refuses_remote_url`; [DESIGN ONLY] mTLS |
| 5 | Gateway admit | box | PNG bytes in memory | gateway process; **box operator can read process memory** | memory for the request | argon2id key (expiring, scoped), body cap enforced while streaming (12 MiB), content-type + magic-byte + Pillow header/CRC checks, pixel/dimension caps, one page, allowlisted query | metadata only: time, keyid, status, bytes, px, counts, closed-vocabulary reason | request end | `tests/test_gateway.py` (auth, 413, image validation, canary); [UNVERIFIED] on a real box |
| 6 | Pipeline | box | PNG in `/dev/shm`, then crops in memory | pipeline process; box operator | tmpfs file for the request only | 0600 temp via `mkstemp`; separate pipeline key; unlink in `finally` | none | `finally: unlink` (success and failure) | `tests/test_pipeline_service.py`, `tests/test_stack_canary.py`; box check `verify_box_t4.sh --post-launch` [UNVERIFIED] |
| 7 | Layout + recognition | box GPU | crops, token streams, extracted text | vLLM + pipeline; box operator | GPU/CPU memory; vLLM prefix cache and multimodal cache disabled | `--no-enable-prefix-caching`, `--mm-processor-cache-gb 0`, request/output logging off, loopback bind, `--api-key` from 0600 file | none (verified by canary against our logs) | process exit / instance destroy | `serve/paddleocr_vl.sh`; [UNVERIFIED] on box |
| 8 | Response | box -> laptop | `{label,bbox,content}` blocks + timings | as stage 4 | none on box | allowlisted response shape (extra upstream fields dropped) | block count only | n/a | `tests/test_gateway.py::test_happy_path_and_response_allowlist` |
| 9 | Parse + score | laptop | statement rows, metrics | operator | `runs/<run>/` (rows, raw blocks, metrics) until deleted | local perms; gitignored | run manifest (no content) | `purge_local.sh --yes --runs` | harness |
| 10 | Teardown | box | everything above | n/a | **instance destroyed; destruction is the only wipe** (no shredding) | `destroy -y`, `show instances/volumes` empty, keys deleted, returned logs scanned | process log entry | vast.ai instance deletion | `docs/PROCESS_LOG.md` per session; runbook section 7 |

## What the box operator can see

The host is rented and untrusted; the GPU is not a confidential-computing device. For the duration of a
session the operator (or anyone with host access) **can read page images and extracted text from memory or
the PCIe bus**, can read the API keys held by the services, and can observe traffic after SSH
termination. Mitigations reduce persistence and blast radius, they do not hide data from the host. Hence:
synthetic data on rented hardware; real statements only on infrastructure we control or after the mTLS,
network-policy and hosting decisions are made [DESIGN ONLY].

Correction recorded 2026-12-18: earlier docs said "pages never leave the laptop" for the layout pipeline.
That was inaccurate: layout *crops* of the transaction tables were already sent to the box. Moving layout
to the box changes the crop to the whole page, not the trust boundary.

## Residual risks

1. Host operator visibility (above). 2. Client cache and `runs/` hold page-derived text, unencrypted. 3. No
confidential computing, no mTLS, no edge rate limiting [DESIGN ONLY]. 4. Paddle layout weights are
`inference.pdiparams` (a Paddle serialization); integrity rests on the pinned sha256, not on the format being
inert. 5. The throwaway SSH key and gateway key are the only authenticators; expiry is 8 h by default.
6. Box egress is not restricted [NOT DONE]; the services make no outbound calls by design, which is
untested against a hostile host.
