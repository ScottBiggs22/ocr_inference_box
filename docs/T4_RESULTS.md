# T4 self-hosted results (2026-12-14, one session)

Val split only (test untouched), synthetic data. Box: one rented Tesla T4 (vast.ai machine 150014, 15360 MiB, sm75, driver 595.71.05, CUDA 13.2), $0.152/hr all-in. Session spend about $0.58 (credit 5.68 to 5.10). Provenance: `results/t4/provenance_verify.txt`, boot log `results/t4/service_qwen.log`.

## Feasibility gate: passed
- `vllm/vllm-openai:v0.35.0` (CUDA 13.2, Python 3.14, index digest `sha256:626d4b15...`, in `serve/images.lock.json`) boots and serves on the T4 with `--dtype half`. No older tag was needed. (Note `torch.cuda.is_bf16_supported()` printed True on this stack; we still ran fp16.)
- Weights verified against `serve/models.lock.json` on the box before serving (sha256, plus git blob hashes for code files). Security checks: bound to 127.0.0.1, 401 without the key, no request bodies in the log, key not in the process list, hygiene scan clean on the box and on the pulled logs.
- Teardown verified: instance destroyed, `show instances` and `show volumes` empty, SSH keys removed from account and laptop.

## PaddleOCR-VL-1.6 (rev `7eb299a0`)
| approach | result |
|---|---|
| whole page, `Table Recognition:` at default 1 MP cap | drops a column (5 cells per row, credit lost): 9% credit exact on 1 page |
| same at 2.8 MP | degenerates into repeated cells |
| **layout pipeline** (PP-DocLayoutV3 on laptop CPU, crops to the server) | **below** |

Layout pipeline, full val (74 pages, PDF and scan), after restricting to the transaction table (run `20261214-094702`):
- numeric exact **99.9%** [99.9 to 100.0] (3 wrong of 5,528); debit 100%, credit 100%, balance 99.9%; date exact 99.6%; reference 100%.
- row recall 99.8%, precision 100%, grid TEDS 0.976, description CER 0.002.
- silent error rate 0.04% (row-level); 1 of 74 pages failed (SE scan page 10: ragged HTML table with dropped cells, reported as a page error, not guessed).
- header recall 0%: the pipeline does not emit header fields (not parsed by this backend).
- Before the table filter (run `093957`), account-info and summary tables became spurious rows (precision 97.8%). The filter is a parser fix chosen from inspecting val output, tuned on val only.
- Throughput: 379.7 s wall for 74 pages at 4 workers (5.1 s/page effective, 37.6 s mean latency). GPU rental share about **$0.19 per 1,000 pages**. **Caveat: this is the lower bound.** Layout detection ran on the laptop CPU and was the bottleneck (the T4 sat mostly idle), and it is not priced. A GPU-hosted layout stage would change both time and cost.

## Qwen3-VL-4B-Instruct (rev `ebb281ec`), fp16: incomplete
- Boots; KV cache only 14,848 tokens (about two concurrent pages). Decode very slow: ~300 s/page latency at 2 concurrent; ~8 tok/s aggregate in the long run. Pilot (3 AE pages, PDF): 100% numeric, header recall 90.9%, 12,303 input / 11,949 output tokens, about $7 per 1,000 pages at that concurrency.
- **No valid val score.** The subset run lost 12 of 22 pages to tunnel drops (silent ~5-minute non-streaming requests timing out on the SSH proxy); those numbers were contaminated and are discarded. Transport retries were added to the backend afterwards but the re-run was stopped at the user's request.
- Next time: stream responses (keeps the tunnel alive), consider the direct SSH port, try AWQ for KV headroom (needs a pinned, checksummed artifact), and run the AE/FR subset first.

## What this does and does not show
- On clean synthetic statements Paddle's pipeline matches the hosted models' accuracy (99.9% vs 100%) at roughly a tenth of Haiku's per-page cost on rented GPU time, with the layout-cost caveat above. Val is saturated, so this is not an accuracy ranking; real GB statements are still needed.
- Paddle yields no header fields and fails loudly (not silently) on malformed tables.
