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

## Session 2: gateway stack + GPU layout (2026-12-18, in progress)

- **Operator approval:** rent approved with a ~$1.50 cap (offer 61018290, machine 157848, Virginia, $0.102/h, T4 15360 MiB 70 W, reliability 0.995, host RAM 62 GB, 32 vCPU). Instance **66599580** created 10:46Z. Throwaway ed25519 key registered (vast key id 2502739), attached.
- **Image:** `vllm/vllm-openai@sha256:bc0445da...` (index digest of `v0.32.0-cu129`; vLLM 0.32.0, torch 2.13.0+cu129). Host driver 580.178.04, `cuda_max_good` 13.0, so the CUDA 13.2 v0.35.0 image was not tried.
- **Deviation from the pinned image:** the image failed to boot (`OSError` loading `libtorchcodec_image.so`: torchcodec was built against CUDA 13, torch is cu129). Fixed by `pip uninstall torchcodec` inside the container (vLLM guards the import and only uses it for audio). Unpinned local change; no network used.
- **Gates:** `verify_box_t4.sh` all PASS (one T4, sm75, 15360 MiB, idle, 59 GB disk, hygiene clean). `verify_weights.py` for PaddleOCR-VL-1.6 @7eb299a0 all `ok`; for PP-DocLayoutV3 @241f8bdf all `ok` (layout loaded from this verified snapshot via `layout_detection_model_dir`, not paddlex's downloader).
- **GPU layout gate: PASSED with option (1).** `paddlepaddle-gpu==3.2.1` from the Paddle cu126 index (sha256 `4de39da9ff4c32acc93b23345a879805b1970fa3f1c5c94fde244eab24d65992`), `paddleocr[doc-parser]==3.8.0`, `paddlex==3.8.0` installed with the hash-pinned PyPI set as constraints (no pinned package changed; `~/pinned_after.txt` on the box). `paddle.utils.run_check()`: "works well on 1 GPU" (compute capability 7.5, driver API 13.0, runtime 12.9). Hashes of the other Paddle-side dependencies are not pinned: [NOT DONE].
- **vLLM:** `GPU_MEM_UTIL=0.55`, model 1.82 GiB, KV cache 307,312 tokens, `--trust-request-mm-kwargs`, no `--trust-remote-code`. GPU memory in use with layout loaded: 8.2 GB of 15.
- **Post-launch gate:** `--post-launch` PASS (all binds loopback; 401 without key on 8000/8080/8090; /docs, /openapi.json, /readyz 404; no secrets in `ps`; no page images in /dev/shm). Two checker bugs found and fixed during the session (no `ss` on the image; wrong HTTP verb for the gateway route).
- **Smoke test:** 1 val page through tunnel + gateway: 0/66 wrong values, 21.9 s (cold). Audit log holds metadata only.
