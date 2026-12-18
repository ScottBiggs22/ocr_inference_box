#!/usr/bin/env bash
# Qwen3-VL-4B-Instruct in fp16 on a T4 (~9 GB weights of 15 GiB). One image per request.
# No --trust-remote-code: architecture is built into vLLM.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_key
MODEL=Qwen/Qwen3-VL-4B-Instruct
export SERVE_DIR
verify_and_pin "$MODEL"
exec vllm serve "$MODEL" --revision "$(locked_revision "$MODEL")" \
  "${COMMON_FLAGS[@]}" \
  --limit-mm-per-prompt '{"image": 1}' \
  --max-model-len "${MAX_MODEL_LEN:-12288}" \
  --gpu-memory-utilization "${GPU_MEM_UTIL:-0.90}"
