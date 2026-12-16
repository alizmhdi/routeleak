#!/usr/bin/env bash
# Defense evaluation: stock router vs salt-aware router (scripts/build_router.sh).
#   Leak:       RQ2 method, per-tenant salts, on /v1/completions and /v1/chat/completions,
#               plus an unsalted run to confirm shared-prefix affinity is unchanged.
#   Efficiency: RQ5 method with every tenant salted.
# Usage: scripts/run_defense.sh [n_replicas] [trials]
set -euo pipefail
cd "$(dirname "$0")/.."
N=${1:-4}
TRIALS=${2:-100}
PYTHON=${PYTHON:-.venv/bin/python}
PATCHED=build/sglang_router_rs.abi3.so
[ -f "$PATCHED" ] || { echo "missing $PATCHED: run scripts/build_router.sh"; exit 1; }
mkdir -p results
LEAK=results/defense_leak_n${N}.jsonl
EFF=results/defense_eff_n${N}.jsonl
: > "$LEAK"
: > "$EFF"
BASE_SEED=${SEED:-$(date +%s)}

launch() {  # stock|saltaware policy
  if [ "$1" = saltaware ]; then
    ROUTER_SO=$PATCHED scripts/launch.sh "$2" "$N"
  else
    ROUTER_SO= scripts/launch.sh "$2" "$N"
  fi
}

i=0
for router in stock saltaware; do
  for ep in completions chat; do
    launch "$router" cache_aware
    $PYTHON routeleak/rq2_composition.py --n-replicas "$N" --trials "$TRIALS" --use-salt --endpoint "$ep" \
      --seed $((BASE_SEED + i)) --tag "${router}_salt_${ep}_n${N}" --out "$LEAK"
    i=$((i + 1))
  done
  launch "$router" cache_aware
  $PYTHON routeleak/rq2_composition.py --n-replicas "$N" --trials "$TRIALS" --endpoint completions \
    --seed $((BASE_SEED + i)) --tag "${router}_nosalt_completions_n${N}" --out "$LEAK"
  i=$((i + 1))
done

for cond in "stock cache_aware" "saltaware cache_aware" "stock round_robin"; do
  read -r router policy <<< "$cond"
  launch "$router" "$policy"
  $PYTHON routeleak/rq5_defense.py --n-replicas "$N" --n-tenants 10 \
    --requests-per-tenant 20 --prompt-words 500 --salt-per-tenant \
    --seed "$BASE_SEED" --tag "${router}_${policy}_salted_n${N}" --out "$EFF"
done
