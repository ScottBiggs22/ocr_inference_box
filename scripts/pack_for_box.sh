#!/usr/bin/env bash
# Build the transfer tarball for a rented, UNTRUSTED GPU box. Adapted from bkn301-inference.
#
# ALLOWLIST: only serve/ (launch scripts, locks, verifiers), gateway/ and pipeline/ (the box services,
# code only) ever travel. The box gets no repo, no data, no labels, no runs and above all no .env (it holds a
# real Anthropic key). A deny-list and a shape-aware credential scan sit on top of the allowlist,
# the manifest is printed, and the pack REFUSES on any hit.
#
#   bash scripts/pack_for_box.sh [OUT.tgz]      write /tmp/ocr-serve.tgz by default
#   bash scripts/pack_for_box.sh --dry-run      checks and manifest only
# Env: PACK_ROOT overrides the repo root (used by the tests).
set -euo pipefail

root="${PACK_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
dry=0; out="/tmp/ocr-serve.tgz"
case "${1:-}" in --dry-run) dry=1 ;; "") ;; *) out="$1" ;; esac

fail=0
bad()  { printf '  \033[31mFAIL\033[0m  %s\n' "$1"; fail=1; }
pass() { printf '  \033[32mPASS\033[0m  %s\n' "$1"; }

case "$root" in
  *baas-poc-templates*) echo "REFUSING: $root is inside baas-poc-templates (the app repo never travels)." >&2; exit 2 ;;
esac
[ -d "$root/serve" ] || { echo "REFUSING: $root/serve does not exist." >&2; exit 2; }

cd "$root"
dirs="serve"; for d in gateway pipeline; do [ -d "$d" ] && dirs="$dirs $d"; done
manifest=$(find $dirs -type f ! -name '.DS_Store' ! -path '*/__pycache__/*' ! -name '*.pyc' | LC_ALL=C sort)
echo "=== Manifest: $(printf '%s\n' "$manifest" | grep -c .) files (allowlist: serve/ gateway/ pipeline/) ==="
printf '%s\n' "$manifest" | sed 's/^/  /'
echo

echo "=== Deny-list ==="
deny=$(printf '%s\n' "$manifest" | grep -E \
  -e '(^|/)\.env($|\.)' -e '(^|/)[A-Za-z_-]*keys?\.json$' -e '(^|/)[a-z_]*api_key[a-z_]*$' -e '(^|/)\.vllm_key$' \
  -e '(^|/)(data|runs|logs|labels|manifests|synthetic_statements)/' \
  -e '\.(pdf|png|jpe?g|jsonl|gguf|safetensors|pem|log)$' -e '(^|/)id_(rsa|ed25519)' || true)
if [ -n "$deny" ]; then bad "denied paths in the payload:"; printf '%s\n' "$deny" | sed 's/^/        /'
else pass "no denied paths"; fi

echo; echo "=== Credential scan ==="
hits=""
while IFS= read -r f; do
  [ -f "$f" ] || continue
  if LC_ALL=C grep -lE 'sk-ant-[A-Za-z0-9_-]{20,}|bkn_live_[0-9a-f]{12}_[A-Za-z0-9_-]{30,}|hf_[A-Za-z0-9]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----' "$f" >/dev/null 2>&1; then
    hits="${hits}${f}"$'\n'
  fi
done <<< "$manifest"
if [ -n "$hits" ]; then bad "credential-shaped material:"; printf '%s' "$hits" | sed 's/^/        /'
else pass "no credential-shaped material"; fi

echo
if [ "$fail" -ne 0 ]; then echo "REFUSING TO PACK: this tarball was going to an untrusted host."; exit 1; fi
if [ "$dry" -eq 1 ]; then echo "Dry run: checks passed, nothing written."; exit 0; fi

COPYFILE_DISABLE=1 tar czf "$out" -T <(printf '%s\n' "$manifest")
echo "Wrote $out ($(du -h "$out" | cut -f1)). Next: scp it, extract to ~/ocr-serve, run serve/verify_box_t4.sh BEFORE any download."
