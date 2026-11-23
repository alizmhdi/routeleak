#!/bin/bash
# SGLang router 0.3.2 under the placement-audit protocol (60 fresh prefix pairs x 5
# seeds per field, probes in random order, recording backends with 150 ms service).
# Each policy gets a freshly started router; the script refuses to run if any port
# is already bound and checks the router is alive before and after measuring
# (an orphaned router once answered on 9203 because the launcher renames itself
# to "sglang::router", which name-based pkill patterns miss).
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
P=$ROOT/.venv/bin/python
OUT=$ROOT/results/affinity; mkdir -p $OUT logs
B1=http://127.0.0.1:9201; B2=http://127.0.0.1:9202; R=http://127.0.0.1:9203
busy() { ss -ltn | grep -q ":$1\b"; }
for port in 9201 9202 9203 29517 29518; do busy $port && { echo "port $port busy; abort"; exit 1; }; done
pids=(); cleanup() { kill "${pids[@]}" 2>/dev/null; }; trap cleanup EXIT
MOCK_DELAY=0.15 BACKEND_ID=pod1 PORT=9201 python3 aibrix/mock_backend.py > logs/sgl_b1.log 2>&1 & pids+=($!)
MOCK_DELAY=0.15 BACKEND_ID=pod2 PORT=9202 python3 aibrix/mock_backend.py > logs/sgl_b2.log 2>&1 & pids+=($!)
sleep 1
sb=0; mport=29517
for policy in cache_aware round_robin; do
  short=${policy%%_*}
  $ROOT/.venv-sglrouter/bin/python -m sglang_router.launch_router --worker-urls $B1 $B2 \
    --policy $policy --host 127.0.0.1 --port 9203 --prometheus-port $mport \
    --worker-startup-timeout-secs 60 > logs/sgl_router_$policy.log 2>&1 &
  rp=$!
  for i in $(seq 1 60); do curl -sf $R/health >/dev/null 2>&1 && break; sleep 1; done
  kill -0 $rp 2>/dev/null || { echo "$policy router died at start"; exit 1; }
  owner=$(ss -ltnp | grep ":9203\b" | grep -o "pid=[0-9]*" | cut -d= -f2 | head -1)
  [ "$owner" = "$rp" ] || { echo "9203 owned by pid $owner, not our router $rp; abort"; exit 1; }
  (cd routeleak && $P validate_fix.py --fresh-per-field --shuffle-probes --seed-base $sb --router $R \
     --backends $B1,$B2 --model mock --fields none,salt,image,chat_template_kwargs --endpoint chat \
     --tag sglang-$policy-chat --save $OUT/sglang_${short}_chat.json > /dev/null)
  (cd routeleak && $P validate_fix.py --fresh-per-field --shuffle-probes --seed-base $((sb+10000)) --router $R \
     --backends $B1,$B2 --model mock --fields none,salt --endpoint completions \
     --tag sglang-$policy-completions --save $OUT/sglang_${short}_completions.json > /dev/null)
  kill -0 $rp 2>/dev/null || { echo "$policy router died during run"; exit 1; }
  kill $rp; for i in $(seq 1 20); do busy 9203 || break; sleep 1; done
  busy 9203 && { echo "router $rp did not release 9203"; exit 1; }
  sb=$((sb+20000)); mport=$((mport+1))
  echo "sglang $policy done (router pid $rp verified) $(date +%T)"
done
echo SGL_DONE $(date +%T)
