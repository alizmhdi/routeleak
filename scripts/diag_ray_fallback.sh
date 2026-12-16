#!/bin/bash
# Diagnose Ray Serve seeds where co-location fell to the smaller victim share:
# record where every probe lands, with and without a pause after the victim burst,
# and check salt forwarding through Ray's ingress. Runs after run_affinity.sh.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
P=$ROOT/.venv/bin/python
OUT=$ROOT/results/affinity; mkdir -p $OUT results/fidelity logs
RY="--router http://127.0.0.1:8610 --backends http://127.0.0.1:8611 --model qwen"
CUDA_VISIBLE_DEVICES= setsid nohup $P routeleak/rayserve_mock_app.py --router prefix \
  --port 8610 --audit-port 8611 > logs/ray_mock_diag.log 2>&1 < /dev/null &
for i in $(seq 1 120); do grep -q READY logs/ray_mock_diag.log 2>/dev/null && break; sleep 2; done
$P routeleak/salt_forwarding_check.py --name ray-serve-2.52-recording-engine $RY \
  --out results/fidelity/rayserve_salt.json > /dev/null
(cd routeleak && $P validate_fix.py --fresh-per-field --shuffle-probes $RY --fields none,salt --endpoint completions \
   --seeds 10 --seed-base 50000 --tag ray-diag-nosettle --save $OUT/ray_diag_nosettle.json > /dev/null)
(cd routeleak && $P validate_fix.py --fresh-per-field --shuffle-probes $RY --fields none,salt --endpoint completions \
   --seeds 10 --seed-base 60000 --settle 15 --tag ray-diag-settle15 --save $OUT/ray_diag_settle15.json > /dev/null)
pkill -f "[r]ayserve_mock_app.py"
echo DIAG_DONE $(date +%T)
