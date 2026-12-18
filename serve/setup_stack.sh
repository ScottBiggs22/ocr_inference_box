#!/usr/bin/env bash
# One-time, ON the box: venv for the gateway + pipeline services. Hash-pinned (PyPI wheels only).
# paddlepaddle-gpu + paddleocr are installed separately (the Paddle index is not PyPI): see
# docs/T4_RUNBOOK.md "GPU layout gate"; record the wheel hashes in the session's process log.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
venv="${OCR_VENV:-$HOME/ocr-venv}"
python3.12 -m venv "$venv"
"$venv/bin/pip" install --require-hashes --only-binary=:all: --no-deps -r "$here/requirements-box.txt"
echo "venv ready: $venv"
