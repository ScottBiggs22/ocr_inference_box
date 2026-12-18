#!/usr/bin/env bash
# PaddleOCR-VL (0.9B) on a T4; PADDLE_VL_VERSION selects 1.6 (default) or 1.8 (must exist in models.lock.json).
# Flags from the vLLM recipe plus our T4/security additions. GPU_MEM_UTIL defaults to 0.55 because the
# layout model (pipeline/) now shares this card; raise it only for a vLLM-only run.
# The recipe's `docker run --privileged -p 8000:8000` is deliberately NOT copied.
# TRUST_REMOTE_CODE=1 adds --trust-remote-code (default off: vLLM 0.35 ships a native Paddle model; with it on, the repo's config class lacked text_config and boot failed). It executes the model repo's .py files: verify_weights.py pins them by
# git blob hash to the revision whose code was reviewed (no subprocess/network/pickle use).
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
require_key
MODEL=PaddlePaddle/PaddleOCR-VL-${PADDLE_VL_VERSION:-1.6}
export SERVE_DIR
verify_and_pin "$MODEL"
# TRUST_REQUEST_MM_KWARGS=1: the PaddleOCR layout pipeline sends per-crop mm_processor_kwargs (pixel limits).
# vLLM refuses these by default (they change preprocessing resource use); only enable with a trusted client
# behind the tunnel + API key.
exec vllm serve "$MODEL" --revision "$(locked_revision "$MODEL")" \
  "${COMMON_FLAGS[@]}" \
  ${TRUST_REMOTE_CODE:+--trust-remote-code} \
  --max-num-batched-tokens 16384 \
  --no-enable-prefix-caching \
  --mm-processor-cache-gb 0 \
  ${MM_PROCESSOR_KWARGS:+--mm-processor-kwargs "$MM_PROCESSOR_KWARGS"} \
  ${TRUST_REQUEST_MM_KWARGS:+--trust-request-mm-kwargs} \
  --max-model-len "${MAX_MODEL_LEN:-12288}" \
  --gpu-memory-utilization "${GPU_MEM_UTIL:-0.55}"
