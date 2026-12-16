#!/usr/bin/env bash
# Contention side channel that SURVIVES correct cache_salt. Launches a router in front
# of the two live vLLM engines (8001/8002) and runs, under one policy:
#   1) full_attack.py --salt   : control -- correct distinct salts should CLOSE the
#      cache-timing channel (top-1 -> ~chance). Proves the cache content channel is gone.
#   2) activity_oracle.py       : the exploit -- co-resident attacker detects the victim's
#      activity via GPU contention, WITH the salt correctly honored.
#
#   scripts/contention.sh <kind> <policy> [rounds]
#   kind: sglang | vllm     policy: cache_aware | round_robin
set -u
KIND="${1:?kind: sglang|vllm}"
POLICY="${2:-cache_aware}"
ROUNDS="${3:-60}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
E1=http://127.0.0.1:8001; E2=http://127.0.0.1:8002; R=http://127.0.0.1:9203
M1=http://127.0.0.1:8001/metrics; M2=http://127.0.0.1:8002/metrics
PY="$ROOT/.venv/bin/python"
OUT="results/contention"; mkdir -p "$OUT"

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

echo "=== CONTROL: cache-timing channel under CORRECT salt (expect top-1 ~ chance) ==="
"$PY" routeleak/full_attack.py --url "$R" --model qwen --endpoint completions \
  --candidates 12 --trials 40 --words 600 --gap 0.2 --salt \
  --tag "$NAME-$POLICY-salted" | tee "$OUT/${KIND}_${POLICY}_salted_fingerprint.json"

echo "=== EXPLOIT: activity oracle via contention, salt honored ==="
"$PY" routeleak/activity_oracle.py --url "$R" --model qwen --rounds "$ROUNDS" \
  --metrics "$M1,$M2" --tag "$NAME-$POLICY" \
  --out "$OUT/${KIND}_${POLICY}_activity.json" | tail -3
