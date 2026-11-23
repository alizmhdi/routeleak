#!/usr/bin/env bash
# Review follow-ups on the real vLLM engines (sgpu7, ports 8001/8002), all with distinct
# salts on /v1/completions and the SAME router binary family (sglang-router 0.3.2):
#   stock   : text-only prefix key (the paper's salt-blind configuration)
#   scoped  : namespace-first key, salt digest BEFORE the text (router-patch/, built by
#             scripts/build_router_host.sh); the only routing change on /v1/completions
#   stock + --attacker-salt : one fixed attacker salt for every probe (identity-bound tenant)
#   stock + --complete      : victims finish 128-token generations; probes time a full
#                             1-token completion instead of the first stream event
# Seeds 1-3, interleaved so variants share engine state and time of day. A fresh router
# is started for every run; the script refuses busy ports and checks that the router it
# started owns 9203 (an orphaned router once answered there).
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
PY=$ROOT/.venv/bin/python
OUT=$ROOT/results/review_ablation; mkdir -p $OUT logs
E1=http://127.0.0.1:8001; E2=http://127.0.0.1:8002; R=http://127.0.0.1:9203
MET="$E1/metrics,$E2/metrics"
busy() { ss -ltn | grep -q ":$1\b"; }
owner() { ss -ltnp | grep ":$1\b" | grep -o "pid=[0-9]*" | cut -d= -f2 | head -1; }
curl -sf $E1/v1/models >/dev/null && curl -sf $E2/v1/models >/dev/null || { echo "engines down"; exit 1; }
SCOPED=$ROOT/build/sglang_router_scoped
[ -f $SCOPED/sglang_router/sglang_router_rs.abi3.so ] || { echo "scoped build missing"; exit 1; }
PYTHONPATH=$SCOPED $PY -c "import sglang_router.sglang_router_rs as m; print('scoped core:', m.__file__)"
$PY -c "import sglang_router.sglang_router_rs as m; print('stock core:', m.__file__)"
sha256sum $SCOPED/sglang_router/sglang_router_rs.abi3.so .venv/lib/python3*/site-packages/sglang_router/sglang_router_rs.abi3.so > $OUT/router_cores.sha256

RP=""
start_router() {  # $1 variant, $2 worker urls (space-separated), $3 health path
  local variant=$1 workers=$2 health=$3 pp=""
  [ "$variant" = scoped ] && pp=$SCOPED
  for port in 9203 29021; do busy $port && { echo "port $port busy; abort"; exit 1; }; done
  PYTHONPATH=$pp $PY -m sglang_router.launch_router --worker-urls $workers \
    --policy cache_aware --host 127.0.0.1 --port 9203 --prometheus-port 29021 \
    --worker-startup-timeout-secs 120 > logs/review_router_$variant.log 2>&1 &
  RP=$!
  for i in $(seq 1 90); do curl -sf $R$health >/dev/null 2>&1 && break; sleep 1; done
  kill -0 $RP 2>/dev/null || { echo "$variant router died"; exit 1; }
  [ "$(owner 9203)" = "$RP" ] || { echo "9203 not owned by our router $RP"; exit 1; }
}
stop_router() {
  kill $RP 2>/dev/null
  for i in $(seq 1 30); do busy 9203 || busy 29021 || break; sleep 1; done
  busy 9203 && { echo "router $RP did not release 9203"; exit 1; }
  RP=""
}
trap '[ -n "$RP" ] && kill $RP 2>/dev/null' EXIT

# 1) Placement check on recording backends: does the scoped key actually separate salts?
#    SKIP_PLACEMENT=1 reuses an earlier, completed check.
if [ -z "${SKIP_PLACEMENT:-}" ]; then
MOCK_DELAY=0.15 BACKEND_ID=pod1 PORT=9201 python3 aibrix/mock_backend.py > logs/review_b1.log 2>&1 & m1=$!
MOCK_DELAY=0.15 BACKEND_ID=pod2 PORT=9202 python3 aibrix/mock_backend.py > logs/review_b2.log 2>&1 & m2=$!
sleep 1
for variant in stock scoped; do
  start_router $variant "http://127.0.0.1:9201 http://127.0.0.1:9202" /health
  (cd routeleak && $PY salt_forwarding_check.py --name sglang-0.3.2-$variant --router $R \
     --backends http://127.0.0.1:9201,http://127.0.0.1:9202 --out $OUT/salt_forwarding_$variant.json > /dev/null)
  (cd routeleak && $PY validate_fix.py --fresh-per-field --shuffle-probes --seed-base 70000 \
     --router $R --backends http://127.0.0.1:9201,http://127.0.0.1:9202 --model mock \
     --fields none,salt --endpoint completions --tag sglang-$variant-placement \
     --save $OUT/placement_$variant.json > /dev/null)
  stop_router
  echo "placement $variant done $(date +%T)"
done
kill $m1 $m2 2>/dev/null
fi

# 2) Timing on real engines.
run() {  # $1 variant  $2 label  $3 seed  $4... extra activity_oracle args
  local variant=$1 label=$2 seed=$3; shift 3
  start_router $variant "$E1 $E2" /v1/models
  $PY routeleak/activity_oracle.py --url $R --model qwen --mode activity --rounds 60 \
    --metrics $MET --seed $seed --tag "sglang-0.3.2-$label-s$seed" "$@" \
    --out $OUT/${label}_activity_s$seed.json | tail -1
  $PY routeleak/activity_oracle.py --url $R --model qwen --mode membership --rounds 40 \
    --candidates 10 --metrics $MET --seed $seed --tag "sglang-0.3.2-$label-s$seed" "$@" \
    --out $OUT/${label}_membership_s$seed.json | tail -1
  stop_router
  echo "$label seed $seed done $(date +%T)"
}
for seed in 1 2 3; do
  run stock  stock  $seed
  run scoped scoped $seed
  run stock  fixedsalt $seed --attacker-salt attacker-tenant-fixed
  run stock  complete  $seed --complete
done
echo REVIEW_ABLATION_DONE $(date +%T)
