#!/usr/bin/env bash
# Run the extended router-audit framework against a locally-launched sglang-router
# plus two GPU-free mock backends. One invocation: launch -> probe -> teardown.
#
#   scripts/run_fidelity_suite.sh <policy> <outdir>
# e.g. scripts/run_fidelity_suite.sh cache_aware results/fidelity_sgpu7
set -u
POLICY="${1:-cache_aware}"
OUT="${2:-results/fidelity_sgpu7}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
mkdir -p "$OUT"
PY="${PY:-$ROOT/.venv/bin/python}"
B1=http://127.0.0.1:9201
B2=http://127.0.0.1:9202
R=http://127.0.0.1:9203

pids=()
cleanup() { kill "${pids[@]}" 2>/dev/null; }
trap cleanup EXIT

# Mock backends (MOCK_DELAY lets a load-aware policy actually spread work).
MOCK_DELAY="${MOCK_DELAY:-0.15}" BACKEND_ID=pod1 PORT=9201 python3 aibrix/mock_backend.py >/tmp/b1.log 2>&1 & pids+=($!)
MOCK_DELAY="${MOCK_DELAY:-0.15}" BACKEND_ID=pod2 PORT=9202 python3 aibrix/mock_backend.py >/tmp/b2.log 2>&1 & pids+=($!)
sleep 1

"$PY" -m sglang_router.launch_router --worker-urls "$B1" "$B2" \
    --policy "$POLICY" --host 127.0.0.1 --port 9203 \
    --worker-startup-timeout-secs 60 >/tmp/router.log 2>&1 & pids+=($!)

# wait for router
for i in $(seq 1 60); do
    curl -sf "$R/health" >/dev/null 2>&1 && break
    sleep 1
done
echo "router up (policy=$POLICY):"; curl -s "$R/health"; echo

echo "### FIDELITY + CONTROL-HEADER + DESYNC ###"
"$PY" routeleak/fidelity_audit.py --name "sglang-router-0.3.2-$POLICY" \
    --router "$R" --backends "$B1,$B2" --out "$OUT/fidelity_$POLICY.json"

echo; echo "### ROUTING-KEY COMPLETENESS (location, policy=$POLICY) ###"
for V in none salt extra_key lora_path image chat_template_kwargs routing_header; do
  "$PY" routeleak/location_attack.py --router "$R" --backends "$B1,$B2" \
      --endpoint chat --prefixes 30 --prefix-words 120 \
      --concurrency 16 --attack-concurrency 1 --vary "$V" 2>&1 | sed -n '1,7p'
  echo "---"
done
echo DONE
