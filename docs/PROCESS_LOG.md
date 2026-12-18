# Process log (auditable record of each box session)

One section per session, filled in as the runbook checklist (`docs/T4_RUNBOOK.md` section 9) is executed.
Evidence is pasted output, not summaries. A step not done is written as "not done".

## Template

- **Session id / date / operator:**
- **Offer:** machine id, GPU, price/hr, host location; instance id; created at (UTC); destroyed at (UTC)
- **Images and versions:** vLLM image tag + digest; Python; paddlepaddle-gpu / paddleocr wheel versions and sha256
- **Models (from `serve/models.lock.json`):** recognizer id + revision; layout model id + revision; `verify_weights.py` output (all `ok`)
- **Flags:** vLLM flags; `GPU_MEM_UTIL`; gateway/pipeline env (no secrets)
- **Gates:** `verify_box_t4.sh` output; `--post-launch` output; unauthenticated curl results
- **Runs:** run ids, backend spec, provenance file, wall clock, cost
- **Teardown:** logs pulled; `--scan-only` result; `destroy -y`; `show instances` `[]`; `show volumes` `[]`; vast ssh keys 0; local keys removed (`purge_local.sh`); credit before/after
- **Deviations / incidents:**

## Session 1: 2026-12-14 (T4, PaddleOCR-VL-1.6 layout pipeline on laptop CPU; Qwen3-VL-4B pilot)

Summarised in `docs/T4_RESULTS.md`. Instance destroyed; `show instances` and `show volumes` empty; vast ssh
keys 0; local key and tunnel removed; log scan clean; credit 5.68 -> 5.10 (about $0.58). Gateway/pipeline
did not exist yet: access was SSH tunnel + vLLM `--api-key` only. The per-session record fields above
(wheel hashes, `--post-launch`) were not collected then.

## Session 2: gateway stack + GPU layout

Not run yet.
