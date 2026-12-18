#!/usr/bin/env bash
# First-boot gate for a rented T4 box. Run BEFORE downloading weights. Adapted from
# bkn301-inference/scripts/verify_box.sh (same hygiene logic and self-test discipline).
#
#   bash serve/verify_box_t4.sh                 full check, on the box
#   bash serve/verify_box_t4.sh --self-test     plant decoys, assert the hygiene scan catches each (no GPU needed)
#   bash serve/verify_box_t4.sh --scan-only DIR hygiene scan of DIR only (also run it on artifacts pulled BACK)
#   bash serve/verify_box_t4.sh --post-launch   after vLLM + ocr_stack are up: binds, 401s, tmpfs, log hygiene
#
# Why each check exists: a listing can be wrong. A different card, a partitioned card or a busy card
# boots and serves happily while invalidating every number we record. The box must also never hold
# data: it is an untrusted host, and this project's data (even synthetic) travels only as requests
# through the SSH tunnel.
set -uo pipefail

fail=0
pass() { printf '  \033[32mPASS\033[0m  %s\n' "$1"; }
warn() { printf '  \033[33mWARN\033[0m  %s\n' "$1"; }
bad()  { printf '  \033[31mFAIL\033[0m  %s\n' "$1"; fail=1; }

hygiene_scan() {
  local root="$1"
  if [ ! -d "$root" ]; then
    bad "scan target '$root' does not exist -- nothing was checked (a vacuous PASS is worse than a FAIL)"
    return
  fi
  # Things that must never exist on an untrusted host: credentials, project data, labels, run outputs.
  local leaks
  leaks=$(find "$root" -maxdepth 6 \( \
        -name '.env' -o -name '.env.*' \
     -o -name 'vast_api_key' -o -name '*api_key*' -o -name '*keys.json' \
     -o -name 'synthetic_statements' -o -name 'ground_truth*' \
     -o -name 'labels' -o -name 'runs' -o -name 'manifests' \
     -o -name '*.pdf' -o -name '*.jsonl' \
     -o -name 'id_rsa' -o -name 'id_ed25519' -o -name '*.pem' \
     \) 2>/dev/null | grep -v '/\.cache/' || true)
  local platform_re='(^|/)\.vast_api_key$|(^|/)\.vast_containerlabel$'
  local injected our
  injected=$(printf '%s' "$leaks" | grep -E "$platform_re" || true)
  our=$(printf '%s' "$leaks" | grep -vE "$platform_re" || true)
  if [ -n "$injected" ]; then
    warn "host-injected platform credential present (expected on vast.ai, instance-scoped):"
    printf '%s\n' "$injected" | sed 's/^/        /'
  fi
  if [ -z "$our" ]; then pass "no credentials or project data present"
  else bad "DATA OR CREDENTIALS ON AN UNTRUSTED HOST -- destroy this box:"; printf '%s\n' "$our" | sed 's/^/        /'; fi

  # Shape-aware credential scan (fixtures like "sk-ant-something" must not trip it).
  local creds
  creds=$(LC_ALL=C grep -rlE --exclude-dir=__pycache__ --exclude-dir=.git --exclude-dir='.venv*' \
      --exclude-dir=.cache --exclude='*.pyc' --exclude='*.safetensors' \
      'sk-ant-[A-Za-z0-9_-]{20,}|bkn_live_[0-9a-f]{12}_[A-Za-z0-9_-]{30,}|hf_[A-Za-z0-9]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----' \
      "$root" 2>/dev/null || true)
  if [ -z "$creds" ]; then pass "no credential-shaped material found"
  else bad "credential-shaped material present:"; printf '%s\n' "$creds" | sed 's/^/        /'; fi
}

if [ "${1:-}" = "--post-launch" ]; then
  echo "=== Post-launch checks (on the box) ==="
  # every listener of ours must be loopback-only
  # listening sockets from /proc (the box image has no ss/netstat); prints ADDR:PORT
  listeners=$(python3 - <<'PY'
import socket, struct
for f, v6 in (("/proc/net/tcp", False), ("/proc/net/tcp6", True)):
    try:
        for line in open(f).read().splitlines()[1:]:
            c = line.split()
            if c[3] != "0A":
                continue
            h, p = c[1].split(":")
            if v6:
                a = socket.inet_ntop(socket.AF_INET6, b"".join(struct.pack("<I", int(h[i:i+8], 16)) for i in range(0, 32, 8)))
            else:
                a = socket.inet_ntoa(struct.pack("<I", int(h, 16)))
            if int(p, 16) in (8000, 8080, 8090):
                print(f"{a}:{int(p, 16)}" if not v6 else f"[{a}]:{int(p, 16)}")
    except OSError:
        pass
PY
)
  [ -n "$listeners" ] || bad "no listeners on 8000/8080/8090: is the stack up?"
  while IFS= read -r l; do
    [ -z "$l" ] && continue
    case "$l" in 127.0.0.1:*|"[::1]:"*) pass "$l is loopback" ;; *) bad "$l is NOT loopback-only" ;; esac
  done <<< "$listeners"
  for spec in "8000:/v1/models" "8080:/v1/ocr/page" "8090:/parse"; do
    port=${spec%%:*}; path=${spec#*:}
    code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$port$path" -d x 2>/dev/null || true)
    [ "$port" = "8000" ] && code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port$path" 2>/dev/null || true)
    [ "$code" = "401" ] && pass "port $port rejects unauthenticated requests (401)" || bad "port $port answered $code without a key (want 401)"
  done
  for path in /docs /openapi.json /readyz; do
    code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:8080$path" 2>/dev/null || true)
    [ "$code" = "404" ] && pass "gateway $path is absent (404)" || bad "gateway $path answered $code (want 404)"
  done
  # no secret in any process argv
  if ps -eo args 2>/dev/null | grep -E 'api-key|bkn_ocr_|--pepper' | grep -v grep >/dev/null; then
    bad "a secret-looking argument is visible in ps"; else pass "no secret-looking arguments in ps"; fi
  # nothing left in tmpfs from requests
  left=$(find /dev/shm -maxdepth 1 -name 'tmp*.png' -o -maxdepth 1 -name 'tmp*.jpg' 2>/dev/null | head -3)
  [ -z "$left" ] && pass "no page images left in /dev/shm" || bad "page images in /dev/shm: $left"
  [ "$fail" -eq 0 ] && echo "Post-launch checks passed." || echo "POST-LAUNCH CHECKS FAILED."
  exit "$fail"
fi

if [ "${1:-}" = "--scan-only" ]; then
  echo "=== Hygiene scan: ${2:?usage: --scan-only DIR} ==="
  hygiene_scan "$2"
  [ "$fail" -eq 0 ] && echo "Hygiene scan clean." || echo "HYGIENE SCAN FAILED."
  exit "$fail"
fi

if [ "${1:-}" = "--self-test" ]; then
  echo "=== verify_box_t4.sh self-test (no GPU) ==="
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  self_fail=0
  mkdir -p "$tmp/clean/tests"
  echo 'BAD = ["sk-ant-something", "hf_token", "bkn_live_"]' > "$tmp/clean/tests/t.py"
  echo 'VLLM_API_KEY is read from a file' > "$tmp/clean/README.md"
  fail=0; hygiene_scan "$tmp/clean" >/dev/null
  if [ "$fail" -eq 0 ]; then printf '  \033[32mOK\033[0m    clean tree passed\n'
  else printf '  \033[31mBROKEN\033[0m a clean tree failed\n'; self_fail=1; fi
  for decoy in '.env' 'config/service_api_key' 'synthetic_statements/pdf/a.pdf' 'data/ground_truth.json' \
               'data/labels/x.json' 'runs/r1/metrics.json' 'data/manifests/splits.json' 'logs/a.jsonl' 'x/id_ed25519'; do
    d="$tmp/decoy-$(echo "$decoy" | tr '/.' '__')"
    mkdir -p "$d/$(dirname "$decoy")"; echo 'real content' > "$d/$decoy"
    fail=0; hygiene_scan "$d" >/dev/null
    if [ "$fail" -ne 0 ]; then printf '  \033[32mOK\033[0m    caught %s\n' "$decoy"
    else printf '  \033[31mMISSED\033[0m %s\n' "$decoy"; self_fail=1; fi
  done
  for shape in "sk-ant-api03-$(printf 'A1b2C3d4E5f6G7h8I9j0%.0s' 1 2)" "hf_$(printf 'aB3dE5gH7jK9mN1pQ3sT5vX7zA9cD1%.0s' 1 2)" \
               "-----BEGIN OPENSSH ""PRIVATE KEY-----"; do
    d="$tmp/decoy-shape-$RANDOM"; mkdir -p "$d"; printf 'KEY = "%s"\n' "$shape" > "$d/cfg.py"
    fail=0; hygiene_scan "$d" >/dev/null
    if [ "$fail" -ne 0 ]; then printf '  \033[32mOK\033[0m    caught credential shape %.12s...\n' "$shape"
    else printf '  \033[31mMISSED\033[0m credential shape %.12s...\n' "$shape"; self_fail=1; fi
  done
  [ "$self_fail" -eq 0 ] && { echo "Self-test passed."; exit 0; }
  echo "SELF-TEST FAILED. Do not rely on this script's hygiene verdict."; exit 1
fi

echo "=== Rented T4 verification ==="
command -v nvidia-smi >/dev/null 2>&1 || { bad "nvidia-smi not found: no usable NVIDIA driver"; exit 1; }

count=$(nvidia-smi --query-gpu=name --format=csv,noheader | wc -l | tr -d ' ')
nvidia-smi --query-gpu=index,name,memory.total,driver_version,compute_cap --format=csv,noheader | sed 's/^/  /'
[ "$count" -eq 1 ] && pass "exactly one GPU visible" || bad "$count GPUs visible: pin with CUDA_VISIBLE_DEVICES or pick a 1x listing"

name=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)
case "$name" in
  *T4*) pass "card is '$name'" ;;
  *)    bad  "card is '$name': not a T4, so these numbers would not be T4 numbers" ;;
esac

cc=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -1 | tr -d ' ')
[ "$cc" = "7.5" ] && pass "compute capability 7.5 (Turing): fp16 only, no FlashAttention-2" \
                  || warn "compute capability '$cc' (expected 7.5)"

mib=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1)
if   [ "$mib" -ge 14500 ]; then pass "VRAM ${mib} MiB (full 16 GB T4)"
else bad "VRAM ${mib} MiB: looks partitioned"; fi

used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)
[ "$used" -lt 500 ] && pass "card is idle (${used} MiB used)" || warn "${used} MiB already in use: another tenant on this card?"

echo "  driver: $(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -1)"
echo "  $(nvidia-smi 2>/dev/null | grep -o 'CUDA Version: [0-9.]*' | head -1)   <- record both"
if command -v python3 >/dev/null 2>&1; then
  python3 - <<'PY' 2>/dev/null || echo "  (torch/vllm not importable here)"
import torch
print("  torch", torch.__version__, "cuda", torch.version.cuda, "| device cap", torch.cuda.get_device_capability(0),
      "| bf16 supported:", torch.cuda.is_bf16_supported())
try:
    import vllm; print("  vllm", vllm.__version__)
except Exception as e:
    print("  vllm import failed:", e)
PY
fi

avail_gb=$(df -Pk "$HOME" | awk 'NR==2 {print int($4/1024/1024)}')
[ "${avail_gb:-0}" -ge 40 ] && pass "disk free ${avail_gb} GB" || bad "disk free ${avail_gb} GB: need >= 40 GB (image layers + ~9 GB weights + cache)"

echo; echo "=== Data hygiene ==="
hygiene_scan "${WORKSPACE:-$HOME/ocr-serve}"

echo
if [ "$fail" -eq 0 ]; then echo "All hard requirements met. Paste this output into docs/T4_RESULTS.md before pulling weights."
else echo "FAILED. Do not benchmark this box."; fi
exit "$fail"
