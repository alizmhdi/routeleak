#!/usr/bin/env bash
# sgpu8 driver: Ray Serve battery (reusing today's Ray activity/identification runs), then
# standalone engines :8001/:8002 for the AIBrix (kind) and SMG batteries, then cleanup.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
export PATH=$HOME/bin:$PATH
mkdir -p results/timing
for pol in prefix default; do for s in 1 2 3; do for m in activity membership; do
  [ -e results/timing/ray_${pol}_${m}_s$s.json ] || \
    cp results/review_ray/${pol}_${m}_s$s.json results/timing/ray_${pol}_${m}_s$s.json
done; done; done
bash scripts/run_timing_battery.sh ray || exit 1
nvidia-smi --query-gpu=memory.used --format=csv,noheader
PY=.venv/bin MEM=0.6 bash scripts/launch_vllm_backends.sh 2 || exit 1
E1PID=$(ss -ltnp | grep ":8001\b" | grep -o "pid=[0-9]*" | cut -d= -f2 | head -1)
E2PID=$(ss -ltnp | grep ":8002\b" | grep -o "pid=[0-9]*" | cut -d= -f2 | head -1)
echo "engines pids $E1PID $E2PID"
kubectl create configmap qwen-forward-src --from-file=tcp_forward.py=aibrix/tcp_forward.py -n default \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f aibrix/qwen-forward-deploy.yaml
kubectl rollout status deployment/qwen-a -n default --timeout=180s
kubectl rollout status deployment/qwen-b -n default --timeout=180s
sleep 20   # let the gateway discover the pods and scrape their metrics
bash scripts/run_timing_battery.sh aibrix smg
kubectl delete -f aibrix/qwen-forward-deploy.yaml --wait=false
kill $E1PID $E2PID 2>/dev/null
echo SGPU8_DRIVER_DONE $(date +%T)
