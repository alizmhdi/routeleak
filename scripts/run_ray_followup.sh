#!/usr/bin/env bash
# sgpu8: after run_battery_sgpu8.sh, rerun the Ray battery; existing files are skipped, so
# this adds only the real-prompt identification runs that the first Ray pass predates.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
until grep -q -E "SGPU8_DRIVER_DONE|abort|died|FAILED|failed|not serving|not up|not owned|did not release" logs/run_battery_sgpu8.log; do sleep 30; done
grep -q SGPU8_DRIVER_DONE logs/run_battery_sgpu8.log || { echo "driver did not finish cleanly; not starting"; exit 1; }
for i in $(seq 1 60); do
  used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | sort -n | tail -1)
  [ "$used" -lt 1000 ] && break; sleep 5
done
echo "gpu max used ${used} MiB"
bash scripts/run_timing_battery.sh ray
echo RAY_FOLLOWUP_DONE $(date +%T)
