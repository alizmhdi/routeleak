#!/usr/bin/env bash
# RQ1: same replicas, swap only the router policy, measure attacker AUC.
# Usage: scripts/run_rq1.sh [n_replicas] [trials]
set -euo pipefail
cd "$(dirname "$0")/.."
N=${1:-4}
TRIALS=${2:-200}
mkdir -p results
OUT=results/rq1_n${N}.jsonl
: > "$OUT"
BASE_SEED=${SEED:-$(date +%s)}
i=0
for policy in random round_robin cache_aware; do
  scripts/launch.sh "$policy" "$N"
  # distinct seed per policy: a reused seed regenerates documents that are
  # already cached from the previous run
  ${PYTHON:-.venv/bin/python} routeleak/rq1_amplification.py --trials "$TRIALS" \
    --seed $((BASE_SEED + i)) --tag "${policy}_n${N}" --out "$OUT"
  i=$((i + 1))
done
