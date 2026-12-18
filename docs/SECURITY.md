# Security posture: OCR service on a rented GPU

Structure and conventions follow `../bkn301-qvac-inference/docs/SECURITY.md` and its `gateway/`. Tags:
**[IMPLEMENTED]** in code with a named test; **[UNVERIFIED]** built but not yet observed on a real box;
**[DESIGN ONLY]**; **[NOT DONE]**. Date: 2026-12-18. See `docs/DOCUMENT_LIFECYCLE.md` for the per-stage view.

## Trust model

```
laptop (trusted) --SSH -L (loopback)--> box: gateway :8080 -> pipeline :8090 -> vLLM :8000   (all 127.0.0.1)
```
The box is rented and **untrusted**; the operator can read memory (no confidential computing). Synthetic data only
until the hosting decision for real statements. mTLS, edge TLS, rate limiting at an edge and NetworkPolicy are
[DESIGN ONLY], to be aligned with the inference boxes once this baseline exists.

## Controls

| Area | Control | Status | Test / evidence |
|---|---|---|---|
| Authn | `bkn_ocr_<keyid>_<token>`; only argon2id(secret+pepper) stored; scopes; **every key expires**; unknown ids burn a dummy verify; generic 401 + `WWW-Authenticate`; reason in audit only | IMPLEMENTED | `test_gateway.py` (bad creds, wrong secret/expired/revoked, key store hashed + 0600) |
| Pepper | **mandatory**, >= 32 chars, from a 0600 file (qvac gap: optional) | IMPLEMENTED | `test_config_fails_closed` |
| Auth DoS | argon2 verification in a bounded pool | IMPLEMENTED | code (`gateway/main.py`); no dedicated test |
| Auth before body | credentials checked before any body byte is read | IMPLEMENTED | `test_unauthenticated_oversize_body_never_read_or_validated` |
| Body size | streaming cap (12 MiB) aborts mid-stream; also pre-checks Content-Length (qvac gap: read-then-check) | IMPLEMENTED | `test_oversize_streamed_body_rejected`, `..._chunked_without_content_length` |
| Input validation | content-type allowlist, magic bytes must match type, Pillow header size cap + decompression-bomb limit, CRC `verify`, single frame, min/max dimension and pixel caps, allowlisted query params, model allowlist | IMPLEMENTED | `test_image_validation`, `test_unknown_query_and_model_rejected` |
| Concurrency | global semaphore, `429 Retry-After` when the queue wait expires | IMPLEMENTED | code; no dedicated test. Per-key quotas [NOT DONE] |
| Surface | only `POST /v1/ocr/page`, `GET /healthz`, `GET /v1/models` (auth); no docs/openapi/readyz/metrics | IMPLEMENTED | `test_docs_routes_absent` |
| Audit | metadata-only JSONL, closed event/reason vocabulary, **failed auth audited** (qvac gap), field allowlist | IMPLEMENTED | `test_canary_content_never_in_audit_or_logs`, `test_stack_canary.py` |
| Response | allowlisted block shape; upstream error bodies discarded; generic errors | IMPLEMENTED | `test_happy_path_and_response_allowlist`, `test_upstream_failure_is_generic` |
| Network (box) | every service binds 127.0.0.1; config refuses other binds/upstreams; SSH tunnel only; no published ports | IMPLEMENTED in config; UNVERIFIED on box | `test_config_fails_closed`; `verify_box_t4.sh --post-launch` |
| Network (client) | client refuses non-loopback URLs unless `--allow-remote-url` | IMPLEMENTED | `test_refuses_remote_url` |
| Secrets | files mode 600 (services refuse otherwise), never argv, throwaway per session; `--post-launch` greps `ps` | IMPLEMENTED; UNVERIFIED on box | `test_key_file_must_be_0600`; vLLM key still passes via env from file (qvac passes in argv: gap avoided) |
| Page persistence | temp image only on tmpfs, unlink in `finally` (also on failure); vLLM prefix/mm caches off; logging off | IMPLEMENTED (service) / UNVERIFIED (vLLM flags on box) | `test_pipeline_service.py` |
| Weight integrity | recognizer and layout weights pinned by HF revision + sha256 / git blob oid in `serve/models.lock.json`; verified before `HF_HUB_OFFLINE=1`; pickle formats refused (`.bin/.pt/.pkl`) | IMPLEMENTED | `test_box_scripts.py`; local V3 file matches the lock sha256 |
| Paddle format | `inference.pdiparams` is a Paddle serialization, not safetensors: integrity is by sha256 only | RISK ACCEPTED | `docs/DOCUMENT_LIFECYCLE.md` residual 4 |
| Dependencies | PyPI wheels hash-pinned (`serve/requirements-box.txt`, `--require-hashes`); `paddlepaddle-gpu`/`paddleocr` from the Paddle index, hashes recorded per session | PARTIAL | process log |
| Image | vLLM pinned by tag + digest (`serve/images.lock.json`) | IMPLEMENTED | lock file |
| Transfer | allowlist tarball (`serve/`, `gateway/`, `pipeline/` code only); deny-list; credential-shape scan; refuses on any hit | IMPLEMENTED | `test_pack_*` |
| Host hygiene | `verify_box_t4.sh` (GPU identity, hygiene scan incl. self-test), `--post-launch` | IMPLEMENTED; post-launch UNVERIFIED on box | `test_box_hygiene_self_test` |
| Teardown | collect, scan, `destroy -y`, verify empty, delete keys, `purge_local.sh` | IMPLEMENTED (procedure) | `docs/PROCESS_LOG.md` |

## Gaps (priority)

- **P0** Real statements on rented hardware: not acceptable without a hosting decision [DESIGN ONLY].
- **P0** mTLS between laptop and box, edge TLS/rate limiting, NetworkPolicy/egress deny on the box [DESIGN ONLY / NOT DONE]. Egress is open on vast.ai; services make no outbound calls by design (untested hostile-host).
- **P1** Long-request keepalive: vast.ai's proxy drops silent ~5 minute requests; pages normally finish well under that. [NOT DONE]
- **P1** Per-key quotas, key revocation without restart (`KeyStore.reload()` is not wired to a signal). [NOT DONE]
- **P1** Local cache and `runs/` are unencrypted page-derived text (rely on FileVault). [NOT DONE]
- **P2** Audit-log rotation/shipping/integrity; CI secret scanning and `pip-audit`; SBOM; image scanning. [NOT DONE]
- **P2** JWT / identity-provider auth (single operator today). [DESIGN ONLY]

## Differences from the qvac gateway (deliberate)

Single-purpose route (not a chat proxy); image validation instead of token estimates; streaming size cap;
mandatory pepper; failed auth audited; no `/readyz` URL leak; no docs routes; loopback-only config; atomic
0600 key store; every key expires. Not carried over: JWT, Prometheus metrics, circuit breaker, wedge
detector (all unnecessary for a single-operator PoC).
