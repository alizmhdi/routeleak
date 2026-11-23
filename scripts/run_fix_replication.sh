#!/bin/bash
# Replicate the stock-vs-patched SMG placement study (results/fix/) under the
# cross-router audit protocol: fresh prefixes per (field, seed), probes in random
# order. Writes results/fix_v2/{STOCK,PATCHED}.json; results/fix/ is untouched.
# Run on sgpu7 from ~/cs699, where smg_stock / smg_patched (smg @ 96f8bd0) live.
set -u
cd ~/cs699
OUT=results/fix_v2; mkdir -p $OUT logs
pids=(); cleanup() { kill "${pids[@]}" 2>/dev/null; }; trap cleanup EXIT
MOCK_DELAY=0.15 BACKEND_ID=pod1 PORT=9201 python3 aibrix/mock_backend.py > logs/fixv2_b1.log 2>&1 & pids+=($!)
MOCK_DELAY=0.15 BACKEND_ID=pod2 PORT=9202 python3 aibrix/mock_backend.py > logs/fixv2_b2.log 2>&1 & pids+=($!)
sleep 2
sb=0
for TAG in STOCK PATCHED; do
  BIN=./smg_$(echo $TAG | tr A-Z a-z)
  $BIN --worker-urls http://127.0.0.1:9201 http://127.0.0.1:9202 --policy cache_aware \
    --host 127.0.0.1 --port 9203 --prometheus-port 29011 > logs/fixv2_$TAG.log 2>&1 &
  rp=$!
  for i in $(seq 1 60); do curl -sf http://127.0.0.1:9203/v1/models >/dev/null 2>&1 && break; sleep 1; done
  .venv/bin/python routeleak/validate_fix.py --fresh-per-field --shuffle-probes --seed-base $sb \
    --router http://127.0.0.1:9203 --backends http://127.0.0.1:9201,http://127.0.0.1:9202 \
    --endpoint chat --tag $TAG-v2 --prefixes 60 --seeds 5 --save $OUT/$TAG.json > /dev/null
  kill $rp; wait $rp 2>/dev/null; sb=$((sb+10000))
  echo "$TAG done $(date +%T)"
done
echo FIXV2_DONE $(date +%T)
