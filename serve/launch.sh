#!/usr/bin/env bash
# Start a script detached, from a FILE (docs/VAST_AI_OPERATIONS.md §7: `pkill -f` and inline launch
# text share a command line and kill your own SSH session). One log + pid file per name.
#   bash serve/launch.sh paddleocr_vl      -> ~/paddleocr_vl.log, pid in ~/paddleocr_vl.pid
#   bash serve/launch.sh ocr_stack         -> ~/ocr_stack.log   (gateway + pipeline; start AFTER vLLM is healthy)
#   bash serve/launch.sh stop              -> stops everything started here
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
umask 077                                  # logs and pids are private to this user
if [ "${1:-}" = "stop" ]; then
  for p in "$HOME"/*.pid; do
    [ -f "$p" ] && kill "$(cat "$p")" 2>/dev/null || true
    rm -f "$p"
  done
  echo stopped; exit 0
fi
name="${1:?usage: launch.sh <paddleocr_vl|ocr_stack|stop>}"
[ -f "$here/$name.sh" ] || { echo "no such script: $name" >&2; exit 2; }
setsid nohup bash "$here/$name.sh" > "$HOME/$name.log" 2>&1 < /dev/null &
echo $! > "$HOME/$name.pid"
disown
echo "started $name (pid $(cat "$HOME/$name.pid")); log: $HOME/$name.log"
echo "wait for readiness:  until curl -sf http://127.0.0.1:\${PORT:-8000}/health >/dev/null; do sleep 2; done"
