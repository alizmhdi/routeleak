#!/usr/bin/env bash
# RQ5: defense cost — cache efficiency under different routing policies
set -euo pipefail
cd "$(dirname "$0")/.."
N=${1:-4}
PYTHON=${PYTHON:-.venv/bin/python}
mkdir -p results
OUT=results/rq5_n${N}.jsonl
: > "$OUT"
BASE_SEED=${SEED:-$(date +%s)}

for policy in cache_aware random round_robin; do
  echo "=== Policy: $policy ==="
  scripts/launch.sh "$policy" "$N"
  $PYTHON routeleak/rq5_defense.py \
    --n-replicas "$N" \
    --n-tenants 10 \
    --requests-per-tenant 20 \
    --prompt-words 500 \
    --seed "$BASE_SEED" \
    --tag "defense_${policy}_n${N}" \
    --out "$OUT"
done
