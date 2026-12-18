#!/usr/bin/env bash
# Shared by the per-model launch scripts. Runs ON the rented (untrusted) box.
#
# Security defaults (docs/T4_RUNBOOK.md, adopted from bkn301-inference/docs/SECURITY.md):
#   * bind 127.0.0.1 only; reach it through an SSH tunnel (the sibling repo's vLLM was observed on 0.0.0.0)
#   * --api-key is REQUIRED, taken from VLLM_API_KEY, read from a 0600 file so it never appears in argv
#   * request/output logging off, explicitly (polarity has changed between vLLM releases)
#   * weights verified against serve/models.lock.json BEFORE serving; then HF_HUB_OFFLINE=1 so the
#     remote code / kernels hub cannot fetch anything at runtime
set -euo pipefail

SERVE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PORT="${PORT:-8000}"
KEY_FILE="${VLLM_KEY_FILE:-$HOME/.vllm_key}"

require_key() {
  if [ ! -s "$KEY_FILE" ]; then
    echo "REFUSING to start: no API key at $KEY_FILE (create it from the laptop, see runbook)." >&2
    exit 2
  fi
  perms=$(stat -c %a "$KEY_FILE" 2>/dev/null || stat -f %Lp "$KEY_FILE")
  if [ "$perms" != "600" ]; then
    echo "REFUSING to start: $KEY_FILE has mode $perms, want 600." >&2
    exit 2
  fi
  VLLM_API_KEY="$(cat "$KEY_FILE")"
  export VLLM_API_KEY
}

locked_revision() {   # locked_revision <model-id>
  python3 - "$1" <<'PY'
import json, os, sys
print(json.load(open(os.path.join(os.environ["SERVE_DIR"], "models.lock.json")))[sys.argv[1]]["revision"])
PY
}

verify_and_pin() {    # verify_and_pin <model-id>: download pinned revision, verify checksums, go offline
  export SERVE_DIR
  python3 "$SERVE_DIR/verify_weights.py" "$1"
  export HF_HUB_OFFLINE=1
}

# Flags every model gets. T4 (Turing, sm75): no bf16, so fp16 is mandatory.
COMMON_FLAGS=(
  --host 127.0.0.1 --port "$PORT"
  --dtype half
  --no-enable-log-requests --no-enable-log-outputs
)
