#!/bin/bash
# SGLang 0.3.2 round-robin control for the placement audit. Separate script: in the
# combined run the round-robin router failed to bind its metrics port (still held by
# the cache-aware router), so the "control" silently measured cache_aware again.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
P=$ROOT/.venv/bin/python
OUT=$ROOT/results/affinity; mkdir -p $OUT logs
B1=http://127.0.0.1:9201; B2=http://127.0.0.1:9202; R=http://127.0.0.1:9203
for port in 9201 9202 9203 29518; do
  if ss -ltn | grep -q ":$port\b"; then echo "port $port busy; abort"; exit 1; fi
done
pids=(); cleanup() { kill "${pids[@]}" 2>/dev/null; }; trap cleanup EXIT
MOCK_DELAY=0.15 BACKEND_ID=pod1 PORT=9201 python3 aibrix/mock_backend.py > logs/sglrr_b1.log 2>&1 & pids+=($!)
MOCK_DELAY=0.15 BACKEND_ID=pod2 PORT=9202 python3 aibrix/mock_backend.py > logs/sglrr_b2.log 2>&1 & pids+=($!)
sleep 1
$ROOT/.venv-sglrouter/bin/python -m sglang_router.launch_router --worker-urls $B1 $B2 \
  --policy round_robin --host 127.0.0.1 --port 9203 --prometheus-port 29518 \
  --worker-startup-timeout-secs 60 > logs/sgl_router_round_robin.log 2>&1 & pids+=($!)
rp=$!
for i in $(seq 1 60); do curl -sf $R/health >/dev/null 2>&1 && break; sleep 1; done
kill -0 $rp 2>/dev/null || { echo "round_robin router died"; exit 1; }
grep -a -q -i "round_robin\|RoundRobin" logs/sgl_router_round_robin.log && echo "policy confirmed in log" || echo "WARNING: policy string not found in log"
(cd routeleak && $P validate_fix.py --fresh-per-field --shuffle-probes --seed-base 20000 --router $R \
   --backends $B1,$B2 --model mock --fields none,salt,image,chat_template_kwargs --endpoint chat \
   --tag sglang-round_robin-chat --save $OUT/sglang_round_chat.json > /dev/null)
(cd routeleak && $P validate_fix.py --fresh-per-field --shuffle-probes --seed-base 30000 --router $R \
   --backends $B1,$B2 --model mock --fields none,salt --endpoint completions \
   --tag sglang-round_robin-completions --save $OUT/sglang_round_completions.json > /dev/null)
kill -0 $rp 2>/dev/null && echo "router still alive at end (good)"
echo SGLRR_DONE $(date +%T)
