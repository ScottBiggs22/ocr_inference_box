#!/usr/bin/env bash
# Delete page-derived data on THIS machine. Dry-run by default; pass --yes to delete.
# Covers: response caches (hold page-derived text), temp images, throwaway keys/tunnel state, local run
# outputs and T4 logs. Never touches data/ or synthetic_statements/ (inputs) or .env.
#   bash scripts/purge_local.sh              list what would go
#   bash scripts/purge_local.sh --yes        delete caches, keys, tunnel files
#   bash scripts/purge_local.sh --yes --runs also delete runs/ (except none kept) and results/
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
yes=0; runs=0
for a in "$@"; do case "$a" in --yes) yes=1 ;; --runs) runs=1 ;; *) echo "unknown arg $a" >&2; exit 2 ;; esac; done
targets=("$root/runs/_cache" "$HOME/.ocr-session")
[ "$runs" -eq 1 ] && targets+=("$root/runs" "$root/results")
for t in "${targets[@]}"; do
  [ -e "$t" ] || { echo "  (absent)  $t"; continue; }
  size=$(du -sh "$t" 2>/dev/null | cut -f1)
  if [ "$yes" -eq 1 ]; then rm -rf -- "$t"; echo "  deleted   $t ($size)"; else echo "  would delete $t ($size)"; fi
done
[ "$yes" -eq 1 ] || echo "Dry run. Re-run with --yes to delete."
