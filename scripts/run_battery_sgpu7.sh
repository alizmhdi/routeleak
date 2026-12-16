#!/usr/bin/env bash
# sgpu7 driver: after the SGLang ablation, reuse its stock-router runs (identical settings,
# seeds 1-3) and run the SGLang and vLLM-router batteries on engines :8001/:8002.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
until grep -q -E "REVIEW_ABLATION_DONE|abort|died|not owned|did not release" logs/run_review_ablation.log; do sleep 20; done
grep -q REVIEW_ABLATION_DONE logs/run_review_ablation.log || { echo "ablation failed; not starting"; exit 1; }
mkdir -p results/timing
for s in 1 2 3; do
  for m in activity membership; do
    [ -e results/timing/sglang_cache_aware_${m}_s$s.json ] || \
      cp results/review_ablation/stock_${m}_s$s.json results/timing/sglang_cache_aware_${m}_s$s.json
  done
done
bash scripts/run_timing_battery.sh sglang vllm
