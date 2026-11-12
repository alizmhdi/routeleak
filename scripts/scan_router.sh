#!/usr/bin/env bash
# Launch a given router in front of two recording mock backends and run the unified
# side-channel scanner (routeleak/scan_router.py). One invocation: launch -> scan ->
# teardown. GPU-free (mock backends stand in for the engine).
#
#   scripts/scan_router.sh <kind> [outdir] [policy]
#   kind: sglang | vllm | litellm
set -u
KIND="${1:?kind: sglang|vllm|litellm}"
OUT="${2:-results/scan}"
POLICY="${3:-cache_aware}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"; mkdir -p "$OUT"
B1=http://127.0.0.1:9201; B2=http://127.0.0.1:9202; R=http://127.0.0.1:9203
TOOLPY="$ROOT/.venv/bin/python"   # has httpx; runs the scanner

pids=(); cleanup() { kill "${pids[@]}" 2>/dev/null; pkill -f mock_backend.py 2>/dev/null; }
trap cleanup EXIT

MOCK_DELAY="${MOCK_DELAY:-0.15}" BACKEND_ID=pod1 PORT=9201 python3 aibrix/mock_backend.py >/tmp/b1.log 2>&1 & pids+=($!)
MOCK_DELAY="${MOCK_DELAY:-0.15}" BACKEND_ID=pod2 PORT=9202 python3 aibrix/mock_backend.py >/tmp/b2.log 2>&1 & pids+=($!)
sleep 1

NAME="$KIND-$POLICY"
case "$KIND" in
  sglang)
    NAME="sglang-router-0.3.2-$POLICY"
    "$ROOT/.venv/bin/python" -m sglang_router.launch_router --worker-urls "$B1" "$B2" \
      --policy "$POLICY" --host 127.0.0.1 --port 9203 \
      --worker-startup-timeout-secs 60 >/tmp/router.log 2>&1 & pids+=($!) ;;
  vllm)
    NAME="vllm-router-0.1.17-$POLICY"
    "$ROOT/.venv-vllmrouter/bin/vllm-router" --worker-urls "$B1" "$B2" \
      --policy "$POLICY" --host 127.0.0.1 --port 9203 \
      --worker-startup-timeout-secs 60 >/tmp/router.log 2>&1 & pids+=($!) ;;
  litellm)
    NAME="litellm-$POLICY"
    "$ROOT/.venv-litellm/bin/litellm" --config /tmp/litellm.yaml \
      --host 127.0.0.1 --port 9203 >/tmp/router.log 2>&1 & pids+=($!) ;;
  *) echo "unknown kind $KIND"; exit 1 ;;
esac

for i in $(seq 1 90); do
  curl -sf "$R/health" >/dev/null 2>&1 && break
  curl -sf "$R/v1/models" >/dev/null 2>&1 && break
  sleep 1
done
echo "router up: $NAME"; (curl -s "$R/health" || curl -s "$R/v1/models") 2>/dev/null | head -c 160; echo

"$TOOLPY" routeleak/scan_router.py --name "$NAME" --router "$R" --backends "$B1,$B2" \
  --endpoint chat --prefixes 30 --concurrency 16 --attack-concurrency 1 \
  --out "$OUT/${KIND}_${POLICY}.json"
echo "=== wrote $OUT/${KIND}_${POLICY}.json ==="
