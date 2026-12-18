#!/usr/bin/env bash
# Start the pipeline service (GPU layout) and the gateway, both on 127.0.0.1. Runs ON the box, after vLLM is up.
# Secrets are 0600 files under ~/.ocr (copied from the laptop over the tunnel's ssh, never in argv/tarball):
#   pipeline_key  gateway_pepper  keys.json (argon2 hashes only); vLLM's key is ~/.vllm_key (same file vLLM reads)
# Required env: VLLM_MODEL_NAME (served model id), PADDLE_PIPELINE_VERSION (v1.6 | v1.8)
set -euo pipefail
umask 077
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
venv="${OCR_VENV:-$HOME/ocr-venv}"
sec="${OCR_SECRETS:-$HOME/.ocr}"
vkey="${VLLM_KEY_FILE:-$HOME/.vllm_key}"
for f in pipeline_key gateway_pepper keys.json; do
  [ -s "$sec/$f" ] || { echo "REFUSING: $sec/$f missing" >&2; exit 2; }
  perms=$(stat -c %a "$sec/$f" 2>/dev/null || stat -f %Lp "$sec/$f")
  [ "$perms" = "600" ] || { echo "REFUSING: $sec/$f has mode $perms, want 600" >&2; exit 2; }
done
# Required env: LAYOUT_MODEL (HF id in models.lock.json, e.g. PaddlePaddle/PP-DocLayoutV3 | PP-DocLayoutV4)
: "${VLLM_MODEL_NAME:?}" "${PADDLE_PIPELINE_VERSION:?}" "${LAYOUT_MODEL:?}"
# layout weights: download the pinned revision, verify sha256/oids, and load ONLY that directory
export SERVE_DIR="$here/serve"
LAYOUT_MODEL_DIR=$(python3 "$here/serve/verify_weights.py" "$LAYOUT_MODEL" | tee /dev/stderr | sed -n 's/^verifying .* in //p')
python3 "$here/serve/verify_weights.py" "$LAYOUT_MODEL" >/dev/null || { echo "layout weights failed verification" >&2; exit 1; }
export LAYOUT_MODEL_DIR LAYOUT_MODEL_NAME="${LAYOUT_MODEL##*/}"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$here" HF_HUB_OFFLINE=1
[ "$(stat -c %a "$vkey" 2>/dev/null || stat -f %Lp "$vkey")" = "600" ] || { echo "REFUSING: $vkey not 0600" >&2; exit 2; }
export VLLM_API_KEY_FILE="$vkey" PIPELINE_API_KEY_FILE="$sec/pipeline_key"
export GATEWAY_PEPPER_FILE="$sec/gateway_pepper" GATEWAY_KEY_STORE="$sec/keys.json"
export GATEWAY_AUDIT_LOG="${GATEWAY_AUDIT_LOG:-$HOME/audit.jsonl}" GATEWAY_HOST=127.0.0.1
# uvicorn: no access log (paths only, but nothing about requests is needed on this host), warning level
"$venv/bin/python" -m uvicorn pipeline.service:app_from_env --factory --host 127.0.0.1 --port 8090 \
  --no-access-log --log-level warning &
pp=$!
trap 'kill $pp 2>/dev/null || true' EXIT
until curl -sf http://127.0.0.1:8090/healthz >/dev/null; do sleep 2; kill -0 $pp || { echo "pipeline died" >&2; exit 1; }; done
exec "$venv/bin/python" -m uvicorn gateway.main:app_from_env --factory --host 127.0.0.1 --port "${GATEWAY_PORT:-8080}" \
  --no-access-log --log-level warning
