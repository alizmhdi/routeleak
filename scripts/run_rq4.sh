#!/usr/bin/env bash
# RQ4: system-prompt fingerprinting via cache-aware routing
# Tests whether attacker can identify victim's system prompt among K candidates
set -euo pipefail
cd "$(dirname "$0")/.."
N=${1:-4}
PYTHON=${PYTHON:-.venv/bin/python}
mkdir -p results
OUT=results/rq4_n${N}.jsonl
: > "$OUT"
BASE_SEED=${SEED:-$(date +%s)}

for policy in cache_aware round_robin; do
  echo "=== Policy: $policy ==="
  scripts/launch.sh "$policy" "$N"
  $PYTHON routeleak/rq4_fingerprint.py \
    --n-replicas "$N" \
    --n-prompts 5 \
    --prompt-words 500 \
    --trials 100 \
    --seed "$((BASE_SEED + $(echo "$policy" | cksum | cut -d' ' -f1)))" \
    --tag "fingerprint_${policy}_n${N}" \
    --out "$OUT"
done
