#!/usr/bin/env bash
# Usage: scripts/launch_rayserve.sh <prefix|default> [replicas] [num_gpus]
# Launches the Ray Serve LLM app (routeleak/rayserve_app.py) in the background
# and waits for the OpenAI ingress to come up on $PORT (default 8000).
set -euo pipefail
cd "$(dirname "$0")/.."

ROUTER=${1:?router: prefix|default}
REPLICAS=${2:-2}
NUM_GPUS=${3:-1}
PORT=${PORT:-8000}
MODEL=${MODEL:-Qwen/Qwen2.5-1.5B-Instruct}
PY=${PY:-.venv/bin/python}
mkdir -p logs

# Clean any prior Ray/Serve state so router policy changes take effect.
.venv/bin/ray stop >/dev/null 2>&1 || true
sleep 2

# setsid fully detaches the server into its own session so it survives the SSH
# connection that launched it closing.
setsid "$PY" routeleak/rayserve_app.py \
  --model "$MODEL" --router "$ROUTER" --replicas "$REPLICAS" \
  --num-gpus "$NUM_GPUS" --port "$PORT" --gpu-mem "${GPU_MEM:-0.45}" \
  < /dev/null > "logs/rayserve_${ROUTER}.log" 2>&1 &
echo "launching ray serve (router=$ROUTER replicas=$REPLICAS num_gpus=$NUM_GPUS) pid=$!"

for _ in $(seq 1 180); do
  if curl -sf "http://127.0.0.1:${PORT}/v1/models" >/dev/null 2>&1; then
    echo "ray serve up on :$PORT (router=$ROUTER)"; exit 0
  fi
  sleep 5
done
echo "FAILED: ray serve did not come up; tail logs/rayserve_${ROUTER}.log"; exit 1
