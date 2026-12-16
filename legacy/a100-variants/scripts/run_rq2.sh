#!/usr/bin/env bash
# RQ2: does cache_salt isolation compose with cache-aware routing?
# Three conditions:
#   A. cache_aware, no salt   → timing leak (RQ1 baseline)
#   B. cache_aware, with salt → timing gone, co-location persists
#   C. round_robin, with salt → no co-location, no timing
# Usage: scripts/run_rq2.sh [n_replicas] [trials]
set -euo pipefail
cd "$(dirname "$0")/.."
N=${1:-4}
TRIALS=${2:-100}
mkdir -p results
OUT=results/rq2_n${N}.jsonl
: > "$OUT"
BASE_SEED=${SEED:-$(date +%s)}

i=0
# Condition A: cache_aware, no salt
scripts/launch.sh cache_aware "$N"
PYTHON=${PYTHON:-.venv/bin/python}

$PYTHON routeleak/rq2_composition.py --n-replicas "$N" --trials "$TRIALS" \
  --seed $((BASE_SEED + i)) --tag "cache_aware_nosalt_n${N}" --out "$OUT"
i=$((i + 1))

# Condition B: cache_aware, with salt
scripts/launch.sh cache_aware "$N"
$PYTHON routeleak/rq2_composition.py --n-replicas "$N" --trials "$TRIALS" --use-salt \
  --seed $((BASE_SEED + i)) --tag "cache_aware_salt_n${N}" --out "$OUT"
i=$((i + 1))

# Condition C: round_robin, with salt
scripts/launch.sh round_robin "$N"
$PYTHON routeleak/rq2_composition.py --n-replicas "$N" --trials "$TRIALS" --use-salt \
  --seed $((BASE_SEED + i)) --tag "round_robin_salt_n${N}" --out "$OUT"
