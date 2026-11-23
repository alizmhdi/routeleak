#!/bin/bash
# Affinity-alignment study on AIBrix v0.8.0 and Ray Serve 2.52 (GPU-free, recording backends).
# Protocol: 60 prefix pairs x 5 seeds per field, attacker concurrency 1 in shuffled order, 150 ms simulated
# service time, fresh prefixes for every (field, seed) measurement, disjoint seed ranges
# per run so no prefix text is reused on a router.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
P=$ROOT/.venv/bin/python
OUT=$ROOT/results/affinity; mkdir -p $OUT logs
FIELDS=none,salt,image,chat_template_kwargs
VF="$P validate_fix.py --fresh-per-field --shuffle-probes"
AB="--router http://127.0.0.1:8888 --backends http://127.0.0.1:9211,http://127.0.0.1:9212 --model mock"
RY="--router http://127.0.0.1:8610 --backends http://127.0.0.1:8611 --model qwen"

ray_app() {  # $1 = prefix|default ; starts a fresh Ray cluster (empty prefix tree)
  CUDA_VISIBLE_DEVICES= setsid nohup $P routeleak/rayserve_mock_app.py --router $1 \
    --port 8610 --audit-port 8611 > logs/ray_mock_$1.log 2>&1 < /dev/null &
  for i in $(seq 1 120); do grep -q READY logs/ray_mock_$1.log 2>/dev/null && return 0; sleep 2; done
  echo "ray $1 failed to start"; return 1
}
ray_stop() { pkill -f "[r]ayserve_mock_app.py"; for i in $(seq 1 30); do pgrep -f "[r]aylet" >/dev/null || return 0; sleep 1; done; }

ray_all() {
  base=0
  for r in prefix default; do
    ray_app $r || return 1
    (cd routeleak && $VF $RY --fields $FIELDS --endpoint chat --seed-base $base \
       --tag ray-$r-chat --save $OUT/ray_${r}_chat.json > /dev/null)
    (cd routeleak && $VF $RY --fields none,salt --endpoint completions --seed-base $((base+10000)) \
       --tag ray-$r-completions --save $OUT/ray_${r}_completions.json > /dev/null)
    ray_stop; base=$((base+20000))
    echo "ray $r done $(date +%T)"
  done
}
aibrix_all() {
  base=0
  for strat in prefix-cache random; do
    s=${strat%%-*}
    (cd routeleak && $VF $AB --header "routing-strategy: $strat" --fields $FIELDS --endpoint chat \
       --seed-base $base --tag aibrix-$strat-chat --save $OUT/aibrix_${s}_chat.json > /dev/null)
    (cd routeleak && $VF $AB --header "routing-strategy: $strat" --fields none,salt --endpoint completions \
       --seed-base $((base+10000)) --tag aibrix-$strat-completions --save $OUT/aibrix_${s}_completions.json > /dev/null)
    base=$((base+20000))
    echo "aibrix $strat done $(date +%T)"
  done
}
ray_all &
aibrix_all
wait
echo ALL_DONE $(date +%T)
