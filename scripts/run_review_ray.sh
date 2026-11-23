#!/usr/bin/env bash
# Contention timing on Ray Serve 2.52 + 2 real vLLM 0.11 replicas (sgpu8, one L40S each),
# distinct salts on /v1/completions. PrefixCacheAffinityRouter vs the default
# power-of-two router as control. Same harness and settings as the SGLang/vLLM runs.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
PY=$ROOT/.venv/bin/python
OUT=$ROOT/results/review_ray; mkdir -p $OUT logs
U=http://127.0.0.1:8000
for router in prefix default; do
  GPU_MEM=0.6 bash scripts/launch_rayserve.sh $router 2 1 || { echo "ray $router failed"; exit 1; }
  if [ $router = prefix ]; then
    $PY routeleak/full_attack.py --url $U --model qwen --endpoint completions \
      --candidates 12 --trials 40 --words 600 --gap 0.2 --salt \
      --tag "rayserve-2.52-$router-salted" > $OUT/${router}_salted_fingerprint.json
    tail -c 400 $OUT/${router}_salted_fingerprint.json; echo
  fi
  for seed in 1 2 3; do
    $PY routeleak/activity_oracle.py --url $U --model qwen --mode activity --rounds 60 \
      --seed $seed --tag "rayserve-2.52-$router-s$seed" --out $OUT/${router}_activity_s$seed.json | tail -1
    $PY routeleak/activity_oracle.py --url $U --model qwen --mode membership --rounds 40 \
      --candidates 10 --seed $seed --tag "rayserve-2.52-$router-s$seed" \
      --out $OUT/${router}_membership_s$seed.json | tail -1
    echo "ray $router seed $seed done $(date +%T)"
  done
  .venv/bin/ray stop > /dev/null 2>&1; sleep 5
done
echo REVIEW_RAY_DONE $(date +%T)
