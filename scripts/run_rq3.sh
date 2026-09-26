#!/usr/bin/env bash
# RQ3: does the router's placement memory outlive the GPU cache?
# Usage: scripts/run_rq3.sh [n_replicas]
set -euo pipefail
cd "$(dirname "$0")/.."
N=${1:-4}
PYTHON=${PYTHON:-.venv/bin/python}
mkdir -p results
OUT=results/rq3_n${N}.jsonl
: > "$OUT"
BASE_SEED=${SEED:-$(date +%s)}

scripts/launch.sh cache_aware "$N"
$PYTHON routeleak/rq3_persistence.py \
  --n-replicas "$N" \
  --filler-batch 50 \
  --max-rounds 40 \
  --extra-rounds 5 \
  --seed "$BASE_SEED" \
  --tag "persistence_n${N}" \
  --out "$OUT"
