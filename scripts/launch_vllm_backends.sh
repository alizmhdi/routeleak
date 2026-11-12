#!/usr/bin/env bash
# Usage: scripts/launch_vllm_backends.sh [n]
# Launches n standalone vLLM OpenAI backend servers on ports 8001..800n, one per
# GPU, from the engine venv (.venv). These are the backends the production-stack
# router (and any other external router) sits in front of. Prefix caching is on by
# default in vLLM V1. served-model-name=qwen to match the probe scripts.
set -euo pipefail
cd "$(dirname "$0")/.."

N=${1:-2}
MODEL=${MODEL:-Qwen/Qwen2.5-1.5B-Instruct}
PY=${PY:-.venv/bin}
MEM=${MEM:-0.45}
mkdir -p logs

for i in $(seq 1 "$N"); do
  port=$((8000 + i)); gpu=$(((i - 1) % 2))
  if curl -sf "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
    echo "backend $i already up on :$port"; continue
  fi
  CUDA_VISIBLE_DEVICES=$gpu setsid "$PY/vllm" serve "$MODEL" \
    --port "$port" --served-model-name qwen \
    --gpu-memory-utilization "$MEM" --max-model-len 8192 \
    < /dev/null > "logs/vllm_backend_$i.log" 2>&1 &
  echo "launched backend $i on :$port gpu=$gpu pid=$!"
done

for i in $(seq 1 "$N"); do
  port=$((8000 + i)); ok=""
  for _ in $(seq 1 150); do
    curl -sf "http://127.0.0.1:$port/health" >/dev/null 2>&1 && { ok=1; echo "backend $i up on :$port"; break; }
    sleep 3
  done
  [ -n "$ok" ] || { echo "FAILED: backend $i (:$port) did not come up; see logs/vllm_backend_$i.log"; exit 1; }
done
echo "all $N backends up"
