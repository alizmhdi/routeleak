#!/usr/bin/env bash
# Gate-3 load sweep: does the anchor-interference read channel survive when every
# engine is busy serving other tenants? Runs the replica-id oracle (n=3) at
# increasing background concurrency per replica and records accuracy vs 1/3.
#
#   primary  : direct-held anchors -> isolates the READ channel under load.
#   stretch  : --route-anchors (fully black-box pinning) at 0 and light load,
#              best-effort (pinning may collapse under load; that is itself a finding).
set -u
cd /home/cc/routeleak
PY=/home/cc/routeleak/.venv/bin/python
OUT=results
LOG=$OUT/loadsweep_run.log
JSONL=$OUT/loadsweep_n3.jsonl
PORTS="30001 30002 30003"
: > "$JSONL"
: > "$LOG"

flush() { for p in $PORTS; do curl -s -m 10 -X POST "http://127.0.0.1:$p/flush_cache" -o /dev/null; done; }

run_level() {  # $1=tag_suffix  $2=per_replica_concurrency  $3=seed  $4=extra_args
  local sfx="$1" C="$2" seed="$3" extra="$4" BG=""
  echo "== $(date +%T) level $sfx per_replica=$C extra='$extra'" | tee -a "$LOG"
  if [ "$C" -gt 0 ]; then
    nohup $PY routeleak/bg_load.py --n-replicas 3 --per-replica "$C" \
        > "$OUT/bg_${sfx}.log" 2>&1 &
    BG=$!
    sleep 15   # let the load ramp and the engines settle into steady contention
    echo "   bg ramp: $(tail -1 "$OUT/bg_${sfx}.log")" | tee -a "$LOG"
  fi
  flush
  # shellcheck disable=SC2086
  $PY routeleak/rq_attack.py --n-replicas 3 --mode replica_id --trials 60 \
      --use-salt --seed "$seed" --tag "loadsweep_${sfx}" \
      --out "$JSONL" --router http://127.0.0.1:30000 $extra 2>&1 | tee -a "$LOG"
  if [ -n "$BG" ]; then kill "$BG" 2>/dev/null; wait "$BG" 2>/dev/null; fi
  sleep 3
}

echo "== $(date +%T) LOAD SWEEP start (read-channel, direct anchors, n=3)" | tee -a "$LOG"
for C in 0 1 2 4 8; do
  run_level "c${C}_n3" "$C" "$((20 + C))" ""
done

echo "== $(date +%T) STRETCH: fully black-box (routed anchors) under load" | tee -a "$LOG"
for C in 0 2; do
  run_level "routed_c${C}_n3" "$C" "$((40 + C))" "--route-anchors"
done

echo "== $(date +%T) DONE" | tee -a "$LOG"
