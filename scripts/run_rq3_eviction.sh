#!/usr/bin/env bash
# RQ3 variant: repeat persistence test with small --max-tree-size
# to trigger router-side eviction and confirm co-location drops.
set -euo pipefail
cd "$(dirname "$0")/.."
N=${1:-4}
PYTHON=${PYTHON:-.venv/bin/python}
mkdir -p results
OUT=results/rq3_eviction_n${N}.jsonl
: > "$OUT"
BASE_SEED=${SEED:-$(date +%s)}

export ROUTER_EXTRA_ARGS="--max-tree-size 5000"
scripts/launch.sh cache_aware "$N"
$PYTHON routeleak/rq3_persistence.py \
  --n-replicas "$N" \
  --filler-batch 50 \
  --max-rounds 40 \
  --extra-rounds 5 \
  --seed "$BASE_SEED" \
  --tag "persistence_eviction_n${N}" \
  --out "$OUT"
