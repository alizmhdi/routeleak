#!/usr/bin/env bash
# Strengthened contention experiments against a router over the 2 live vLLM engines:
#   1) MEMBERSHIP under correct salt (recover which of K prompts) + no-load control
#   2) victim-load SENSITIVITY sweep (how faint a victim is still detectable)
#   3) NOISE robustness (background tenants generating ambient load)
#
#   scripts/strengthen.sh <kind> <policy>
set -u
KIND="${1:?kind: sglang|vllm}"
POLICY="${2:-cache_aware}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
E1=http://127.0.0.1:8001; E2=http://127.0.0.1:8002; R=http://127.0.0.1:9203
M="http://127.0.0.1:8001/metrics,http://127.0.0.1:8002/metrics"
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
T="$NAME-$POLICY"

echo "=== MEMBERSHIP under correct salt (K=10) ==="
"$PY" routeleak/activity_oracle.py --url "$R" --mode membership --candidates 10 \
  --rounds 40 --metrics "$M" --tag "$T" --out "$OUT/${KIND}_${POLICY}_membership.json" | grep SUMMARY
echo "=== MEMBERSHIP control (--no-victim-load, expect ~chance) ==="
"$PY" routeleak/activity_oracle.py --url "$R" --mode membership --candidates 10 \
  --rounds 40 --no-victim-load --tag "$T-ctrl" \
  --out "$OUT/${KIND}_${POLICY}_membership_control.json" | grep SUMMARY

echo "=== SENSITIVITY: victim concurrency sweep (activity AUC vs load) ==="
for vc in 1 2 4 8; do
  "$PY" routeleak/activity_oracle.py --url "$R" --mode activity --rounds 30 \
    --victim-conc "$vc" --metrics "$M" --tag "$T-vc$vc" \
    --out "$OUT/${KIND}_${POLICY}_sens_vc${vc}.json" | grep SUMMARY | \
    sed "s/^/vc=$vc /"
done

echo "=== NOISE robustness (4 background tenants) ==="
"$PY" routeleak/activity_oracle.py --url "$R" --mode activity --rounds 40 \
  --noise-conc 4 --metrics "$M" --tag "$T-noise" \
  --out "$OUT/${KIND}_${POLICY}_noise.json" | grep SUMMARY
