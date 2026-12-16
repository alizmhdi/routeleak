#!/usr/bin/env bash
# sgpu8: after the Ray follow-up, bring engines + AIBrix forwarding pods back and test
# whether first-event stream closure cancels engine work on each path:
#   direct engine :8001 | kubectl port-forward :8888 | envoy NodePort on the kind node.
# Leaves engines and pods running for the AIBrix rerun.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
export PATH=$HOME/bin:$PATH
until grep -q -E "RAY_FOLLOWUP_DONE|not starting|abort|died|FAILED|failed" logs/run_ray_followup.log; do sleep 20; done
grep -q RAY_FOLLOWUP_DONE logs/run_ray_followup.log || { echo "ray follow-up failed"; exit 1; }
for i in $(seq 1 60); do
  used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | sort -n | tail -1)
  [ "$used" -lt 1000 ] && break; sleep 5
done
PY=.venv/bin MEM=0.6 bash scripts/launch_vllm_backends.sh 2 || exit 1
kubectl apply -f aibrix/qwen-forward-deploy.yaml
kubectl rollout status deployment/qwen-a -n default --timeout=180s
kubectl rollout status deployment/qwen-b -n default --timeout=180s
sleep 20
NP=$(kubectl get svc -n envoy-gateway-system envoy-aibrix-system-aibrix-eg-903790dc -o jsonpath='{.spec.ports[0].nodePort}')
NODE=$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
echo "nodeport url http://$NODE:$NP"
M=http://127.0.0.1:8001/metrics,http://127.0.0.1:8002/metrics
for u in http://127.0.0.1:8001 http://127.0.0.1:8888 http://$NODE:$NP; do
  for strat in prefix-cache random; do
    .venv/bin/python routeleak/cancel_check.py --url $u --metrics $M --header "routing-strategy: $strat"
    sleep 8
  done
done
echo DIAG_DONE $(date +%T)
