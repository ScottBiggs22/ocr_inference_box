# Self-hosted inference on a rented T4 (vast.ai)

Mechanics (CLI install, offer-id churn, SSH config, `destroy -y`, billing) are in
`../bkn301-inference/docs/VAST_AI_OPERATIONS.md`; the trust model is in its `docs/SECURITY.md`. This runbook is only what differs for our OCR bake-off.

## 0. The rules

1. **The host is untrusted.** The box gets `serve/` and nothing else: no repo, no `.env` (real Anthropic key), no data, labels or runs. Pages reach the model as requests through an SSH tunnel. Even though the documents are synthetic, keep this habit for real documents.
2. **The human sets the vast.ai key** (`vastai set api-key ...`); the agent never sees it, and asks before `create` (spends money) and before `destroy` if anything is unretrieved.
3. **vLLM listens on 127.0.0.1, with `--api-key`** (from `VLLM_API_KEY`, read from a 0600 file, never argv), request/output logging off, no published ports.
4. **Weights are checksum-verified against `serve/models.lock.json`** before serving, then `HF_HUB_OFFLINE=1`. `--trust-remote-code` (PaddleOCR-VL only) runs the repo's `.py`; those files were reviewed at the pinned revision (no subprocess/network/pickle use; only torch/transformers imports) and are pinned by git blob hash.
5. **Destroy, never stop**, then verify nothing is left.

## 1. Pre-flight (laptop, free)

```bash
bash scripts/pack_for_box.sh --dry-run        # manifest + deny-list + credential scan; read it
bash serve/verify_box_t4.sh --self-test       # hygiene scan catches its decoys
.venv/bin/python -m pytest -q
```

## 2. Pick an offer

```bash
vastai search offers 'gpu_name=Tesla_T4 num_gpus=1 rentable=true reliability2>0.98 disk_space>60' -o 'dph_total' --raw
```
(Filter by `gpu_name`, see the operations doc, trap 1; the exact name string may differ: check `vastai search offers --help` / a bare result.) Require: `gpu_ram` ≈ 15360 MiB, `gpu_max_power` ≈ 70 W, `cuda_max_good` ≥ the image's CUDA (below), reliability > 0.98, `inet_down` decent. Pick by `machine_id`, re-resolve the offer `id` right before `create`.

**Image candidates (try in order; whether any supports Turing sm75 is UNVERIFIED until a T4 boots it):**

| Tag | CUDA | Digest (amd64) |
|---|---|---|
| `vllm/vllm-openai:v0.35.0` | 13.2 (Python 3.14) | `sha256:2bc6605f...` |
| `vllm/vllm-openai:v0.32.0-cu129` | 12.9 | `sha256:be7326dd...` |
| `vllm/vllm-openai:v0.28.0-cu129` | 12.9 (the text box's vLLM version) | `sha256:50509e70...` |

Full digests: `serve/images.lock.json`. CUDA 12.9 images were dropped after v0.32, so older tags are the only 12.x route. Recipe needs vLLM ≥ 0.11.1. Record the winner and its digest in `docs/T4_RESULTS.md`.

## 3. Create, connect, ship

```bash
vastai create instance <FRESH_OFFER_ID> --image vllm/vllm-openai:<tag> --disk 60 --ssh --direct \
   --label ocr-t4 --cancel-unavail            # prints instance_api_key: a secret, do not paste it onward
KEY=$HOME/.ssh/vastai_ocr_throwaway; ssh-keygen -t ed25519 -N '' -f $KEY -C throwaway-$(date +%Y%m%d)
vastai create ssh-key "$(cat $KEY.pub)"; vastai attach ssh <INSTANCE_ID> "$(cat $KEY.pub)"
# write an ssh config file (Host vastbox ...) as in the operations doc; never inline -i flags in zsh

bash scripts/pack_for_box.sh /tmp/ocr-serve.tgz
scp -F /tmp/vast_ssh_config /tmp/ocr-serve.tgz vastbox:/root/
ssh -F /tmp/vast_ssh_config vastbox 'mkdir -p ocr-serve && tar xzf ocr-serve.tgz -C ocr-serve && ls ocr-serve/serve'
```

Throwaway server key, sent on stdin so it never appears in a process list or shell history:
```bash
export VLLM_API_KEY="$(openssl rand -hex 24)"            # laptop only; used by run_eval
printf %s "$VLLM_API_KEY" | ssh -F /tmp/vast_ssh_config vastbox 'umask 077; cat > ~/.vllm_key'
```

## 4. Gate: verify the box BEFORE downloading weights

```bash
ssh -F /tmp/vast_ssh_config vastbox 'cd ocr-serve && WORKSPACE=$HOME/ocr-serve bash serve/verify_box_t4.sh' | tee provenance_verify.txt
```
Fails on: not exactly one Tesla T4, VRAM < 14.5 GiB, disk < 40 GB, data/credentials present. A failure means destroy and rebook. Keep the output: it is the box provenance for the manifest. Also note whether torch/vllm import in this image and whether `bf16 supported` is False.

## 5. Serve (from a file, detached)

```bash
ssh -F /tmp/vast_ssh_config vastbox 'cd ocr-serve && vllm serve --help 2>&1 | grep -iE "no-enable-log|max-num-batched|mm-processor-cache|limit-mm" '   # flags exist in this tag?
ssh -F /tmp/vast_ssh_config vastbox 'cd ocr-serve && bash serve/launch.sh paddleocr_vl'
# cold start: poll /health; record KV cache size and memory
ssh -F /tmp/vast_ssh_config vastbox 'grep -iE "kv cache|attention backend|engine|dtype|compute capab|bf16|error" ~/service.log | head -40; nvidia-smi --query-gpu=memory.used,memory.total --format=csv'
```
**Gate:** if no candidate tag boots on sm75, stop and report (do not improvise another stack). Tune `MAX_MODEL_LEN` / `GPU_MEM_UTIL` via env before `launch.sh`, record what was used. `launch.sh` verifies weights first; a mismatch aborts.

Security checks on the live server (record the outputs):
```bash
ssh ... vastbox 'ss -ltnp | grep 8000'                                   # must show 127.0.0.1:8000, not 0.0.0.0
ssh ... vastbox 'curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/v1/models'   # 401 without the key
ssh ... vastbox 'grep -ciE "prompt|base64" ~/service.log'                # no request bodies in the log
```

## 6. Measure (client on the laptop, through the tunnel)

```bash
ssh -F /tmp/vast_ssh_config -N -L 127.0.0.1:8000:127.0.0.1:8000 vastbox &      # the only way in
curl -s -H "Authorization: Bearer $VLLM_API_KEY" http://127.0.0.1:8000/v1/models

REV=7eb299a0d1cc8368566523e2f75a2aea95033bb5   # from serve/models.lock.json
.venv/bin/python -m evaluation.run_eval --backend vllm:PaddlePaddle/PaddleOCR-VL-1.6 --model-revision $REV \
    --split val --limit-pages 1 --max-docs 1 --variants pdf --workers 1 --gpu-hourly-usd <price> \
    --provenance-file provenance_verify.txt                      # smoke test, then 3-page pilot, then full val
```
Inspect the first raw outputs (`runs/<id>/pages/...`) before scoring everything: confirm what Paddle's `Table Recognition:` actually returns (HTML vs OTSL) and fix `src/backends/table_rows.py` if needed. Try `--workers 1,4,8` and record s/page and $ per 1,000 pages at each. Then stop the model (`bash serve/launch.sh stop`), launch `qwen3_vl_4b`, repeat with `--backend vllm:Qwen/Qwen3-VL-4B-Instruct --model-revision ebb281ec70b05090aa6165b016eac8ec08e71b17`.

Latency note: the client is on the laptop, so tunnel RTT is included; with pages taking seconds this is small, but say so in the report. The cost figure is GPU rental from wall clock at that concurrency, excluding setup and idle time.

## 7. Teardown (collect first; the disk is not recoverable)

```bash
scp -F /tmp/vast_ssh_config vastbox:'~/service.log' ./results/t4/            # then: bash serve/verify_box_t4.sh --scan-only ./results/t4
vastai destroy instance <ID> -y        # -y is required non-interactively
vastai show instances --raw            # must be []
vastai show volumes --raw              # must be []
vastai delete ssh-key <KEY_ID>; rm -f ~/.ssh/vastai_ocr_throwaway* ~/.ssh/known_hosts_vastai
kill %1                                # the tunnel; unset VLLM_API_KEY
```
Then record results in `docs/T4_RESULTS.md` and update the README results table.

## 7b. Lessons from the first session (read before the next one)

- **vLLM 0.35.0 (CUDA 13.2) boots fine on the T4 (sm75, fp16).** No older tag was needed.
- **PaddleOCR-VL: do NOT use `--trust-remote-code`** with vLLM 0.35 (the repo's config class has no `text_config`; boot fails). The native vLLM model works; `serve/paddleocr_vl.sh` defaults it off.
- **Whole-page `Table Recognition:` does not work on these statements** (1 MP default cap drops a column; 2.8 MP degenerates into repeated cells). Use the layout pipeline: `.venv-paddle` on the laptop (`python3.12 -m venv .venv-paddle && .venv-paddle/bin/pip install paddlepaddle==3.2.1 "paddleocr[doc-parser]>=3.6.0"`), run via `--backend paddle-pipeline:PaddlePaddle/PaddleOCR-VL-1.6`. The pipeline sends per-crop `mm_processor_kwargs`, so launch the server with `TRUST_REQUEST_MM_KWARGS=1 bash serve/launch.sh paddleocr_vl`. Layout detection (PP-DocLayoutV3) ran on laptop CPU and was the bottleneck; the GPU sat mostly idle. **Superseded by section 9** (layout on the box GPU behind the gateway). Its weights are now pinned in `serve/models.lock.json`.
- **Local port 8000 may be taken** (a stub was listening): tunnel to local 18000 and pass `--base-url http://127.0.0.1:18000/v1`. Check the tunnel with `curl` before every run.
- **The tunnel dies** (and `ssh -f` children get reaped with the tool call): run it in a reconnect loop as a managed background task. A dead tunnel shows up as 100% failed pages with "Connection error", not as wrong numbers. macOS has no `setsid`.
- **Qwen3-VL-4B fp16** leaves only ~14.8k tokens of KV cache (about two concurrent pages) and decodes ~12 tok/s per stream, so a dense page takes minutes. AWQ would free memory but is not pinned/checksummed yet.
- The first cost to watch is idle GPU time: loading models and debugging dominate the bill, not benchmarking.

## 8. Not covered (do not read absence as endorsement)

Production posture: mTLS laptop<->box and to the engine, edge TLS/rate limiting, NetworkPolicy and egress deny, hosting of real statements. See `docs/SECURITY.md` (gaps). The box-side gateway (`gateway/`) is modelled on `bkn301-qvac-inference/gateway`, with image-appropriate limits.

## 9. Gateway stack session (GPU layout behind an authenticating gateway)

Supersedes the laptop-CPU layout pipeline. Laptop = render + parse + score; box = gateway -> pipeline (GPU layout) -> vLLM. Record everything in `docs/PROCESS_LOG.md` (Session 2 template). Sections 1-4 and 7 apply unchanged (offer, create, verify, teardown); spend needs the operator's go-ahead.

Checklist (paste evidence into the log):
1. **Laptop secrets** (`mkdir -m 700 ~/.ocr-session`): `python -m gateway.mint_key --store ~/.ocr-session/keys.json --pepper-file ~/.ocr-session/pepper --out ~/.ocr-session/client_key --ttl-hours 8`; also `openssl rand -base64 36 > ~/.ocr-session/pipeline_key` and a vLLM key file (all `chmod 600`). Nothing secret goes in the tarball.
2. `bash scripts/pack_for_box.sh` (refuses on any hit); scp tarball; extract to `~/ocr-serve`; scp the four secrets into `~/.ocr/` (`pipeline_key gateway_pepper keys.json`, mode 600) and the vLLM key to `~/.vllm_key`.
3. `bash serve/verify_box_t4.sh` (GPU + hygiene). Fail = destroy and rebook.
4. `bash serve/setup_stack.sh` (hash-pinned venv). **GPU layout gate:** install `paddlepaddle-gpu` (CUDA 12.x wheel from the Paddle index) and `paddleocr[doc-parser]` into `~/ocr-venv`, record wheel names/sha256, check `paddle.utils.run_check()` on the T4. If it fails: (2) pinned ONNX layout export on `onnxruntime-gpu` (verify against Paddle output on val pages), else (3) CPU layout on the box. Record which in the log.
5. Start vLLM: `PADDLE_VL_VERSION=1.6 TRUST_REQUEST_MM_KWARGS=1 bash serve/launch.sh paddleocr_vl` (weights verified first; `GPU_MEM_UTIL` defaults to 0.55 to leave room for layout; tune).
6. Start the stack: `VLLM_MODEL_NAME=PaddlePaddle/PaddleOCR-VL-1.6 PADDLE_PIPELINE_VERSION=v1.6 bash serve/launch.sh ocr_stack`.
7. `bash serve/verify_box_t4.sh --post-launch` (loopback binds, 401 without key, no docs routes, no secrets in `ps`, tmpfs clean).
8. Tunnel (managed loop, laptop): `ssh -N -L 18080:127.0.0.1:8080 ...`. Then `export GATEWAY_API_KEY_FILE=~/.ocr-session/client_key` and run `python -m evaluation.run_eval --backend ocr-gateway:paddleocr-vl --base-url http://127.0.0.1:18080 --split val --gpu-hourly-usd <price> --provenance-file <file>`.
9. Canary: submit one synthetic page with a unique string, then grep the box's `audit.jsonl`, `*.log` and `/dev/shm` for it; paste the result.
10. Teardown per section 7 plus `bash scripts/purge_local.sh --yes`.

1.8: set `PADDLE_VL_VERSION=1.8`, `PADDLE_PIPELINE_VERSION=v1.8`, `VLLM_MODEL_NAME=PaddlePaddle/PaddleOCR-VL-1.8`; the layout model is PP-DocLayoutV4 (locked). Re-run the vLLM boot gate (documented vLLM version for 1.8 is older than ours) and re-check `--trust-remote-code` need.
