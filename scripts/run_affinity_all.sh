#!/bin/bash
# Full GPU-free placement audit: AIBrix + Ray Serve, SGLang, then the Ray fallback diagnostic.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"; mkdir -p logs
bash scripts/run_affinity.sh > logs/run_affinity.log 2>&1 &
bash scripts/run_affinity_sglang.sh > logs/run_affinity_sglang.log 2>&1 &
wait
bash scripts/diag_ray_fallback.sh > logs/diag_ray_fallback.log 2>&1
echo AUDIT_ALL_DONE $(date +%T)
