#!/usr/bin/env bash
# sgpu8: rerun the AIBrix battery through the envoy gateway's NodePort on the kind node.
# The first AIBrix pass went through `kubectl port-forward`, which delayed stream
# cancellation (~16 requests still running 0.2 s after closing them, vs 0 via the NodePort;
# logs/diag_aibrix_cancel.log), so abandoned victim generations piled up on both engines.
# Those runs are kept in results/timing_invalid/aibrix_portforward/. Then: Ray Serve
# cancellation check from its exported engine metrics.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
export PATH=$HOME/bin:$PATH
mkdir -p results/timing_invalid/aibrix_portforward
mv results/timing/aibrix_* results/timing_invalid/aibrix_portforward/ 2>/dev/null
NP=$(kubectl get svc -n envoy-gateway-system envoy-aibrix-system-aibrix-eg-903790dc -o jsonpath='{.spec.ports[0].nodePort}')
NODE=$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
echo "aibrix url http://$NODE:$NP"
AIBRIX_URL=http://$NODE:$NP bash scripts/run_timing_battery.sh aibrix || exit 1
kubectl delete -f aibrix/qwen-forward-deploy.yaml --wait=false
for p in 8001 8002; do
  pid=$(ss -ltnp | grep ":$p\b" | grep -o "pid=[0-9]*" | cut -d= -f2 | head -1); [ -n "$pid" ] && kill $pid
done
for i in $(seq 1 60); do
  used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | sort -n | tail -1)
  [ "$used" -lt 1000 ] && break; sleep 5
done
GPU_MEM=0.6 bash scripts/launch_rayserve.sh prefix 2 1 || exit 1
MP=$(.venv/bin/ray list nodes --detail 2>/dev/null | grep -o "metrics_export_port: [0-9]*" | head -1 | awk '{print $2}')
echo "ray metrics port $MP"
sleep 15
curl -s 127.0.0.1:$MP/metrics | grep -i "num_requests_running" | grep -v "^#" | head -5
for name in $(curl -s 127.0.0.1:$MP/metrics | grep -v "^#" | grep -o "^[A-Za-z_:]*num_requests_running" | sort -u); do
  echo "== $name"
  .venv/bin/python routeleak/cancel_check.py --url http://127.0.0.1:8000 --metrics http://127.0.0.1:$MP/metrics \
    --metric "$name" --max-tokens 4000 --at 0.2,3,15,30
done
.venv/bin/ray stop >/dev/null 2>&1
echo AIBRIX_RERUN_DONE $(date +%T)
