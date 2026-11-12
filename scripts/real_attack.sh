#!/usr/bin/env bash
# Real-engine end-to-end side-channel test: launch a router in front of the two live
# vLLM engines (ports 8001/8002) and run the black-box prefix-fingerprinting attack
# (routeleak/full_attack.py) under cache_aware vs round_robin (control).
#
#   scripts/real_attack.sh <kind> <policy> [K] [trials]
#   kind: sglang | vllm
set -u
KIND="${1:?kind: sglang|vllm}"
POLICY="${2:-cache_aware}"
K="${3:-12}"
TRIALS="${4:-60}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
E1=http://127.0.0.1:8001; E2=http://127.0.0.1:8002; R=http://127.0.0.1:9203
TOOLPY="$ROOT/.venv/bin/python"

pids=(); cleanup() { kill "${pids[@]}" 2>/dev/null; }
trap cleanup EXIT

case "$KIND" in
  sglang) NAME="sglang-router-0.3.2"
    "$ROOT/.venv/bin/python" -m sglang_router.launch_router --worker-urls "$E1" "$E2" \
      --policy "$POLICY" --host 127.0.0.1 --port 9203 \
      --worker-startup-timeout-secs 120 >/tmp/rr.log 2>&1 & pids+=($!) ;;
  vllm) NAME="vllm-router-0.1.17"
    "$ROOT/.venv-vllmrouter/bin/vllm-router" --worker-urls "$E1" "$E2" \
      --policy "$POLICY" --host 127.0.0.1 --port 9203 \
      --worker-startup-timeout-secs 120 >/tmp/rr.log 2>&1 & pids+=($!) ;;
  *) echo "unknown kind"; exit 1 ;;
esac

for i in $(seq 1 90); do curl -sf "$R/v1/models" >/dev/null 2>&1 && break; sleep 1; done
echo "router up: $NAME policy=$POLICY"

"$TOOLPY" routeleak/full_attack.py --url "$R" --model qwen --endpoint completions \
  --candidates "$K" --trials "$TRIALS" --words 600 --gap 0.2 \
  --tag "$NAME-$POLICY"
