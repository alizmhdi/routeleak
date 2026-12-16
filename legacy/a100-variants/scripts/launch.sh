#!/usr/bin/env bash
# Usage: scripts/launch.sh <policy> [n_replicas]
#   policy: round_robin | cache_aware | random | power_of_two
# Starts n_replicas SGLang engines in Docker containers and the SGLang router
# on port 30000. Logs go to logs/.
#   GPUS: space-separated devices, replica i on GPUS[(i-1) % len]. Default
#         "0 1" (the 2-GPU testbed). For MIG, pass the MIG UUIDs from
#         scripts/mig.sh up, e.g. GPUS="MIG-aaa MIG-bbb".
set -euo pipefail
cd "$(dirname "$0")/.."

POLICY=${1:?policy}
N=${2:-4}
MODEL=${MODEL:-Qwen/Qwen2.5-0.5B-Instruct}
IMAGE=${SGLANG_IMAGE:-lmsysorg/sglang:v0.5.19-cu129}
read -r -a GPU_LIST <<< "${GPUS:-0 1}"
NG=${#GPU_LIST[@]}
PER_GPU=$(( (N + NG - 1) / NG ))
MEM=$(python3 -c "print(round(0.85 / $PER_GPU, 2))")
mkdir -p logs

# Share the host's HF cache so models aren't re-downloaded per container.
HF_CACHE="${HF_HOME:-$HOME/.cache/huggingface}"
mkdir -p "$HF_CACHE"

wait_healthy() {  # url
  until curl -sf "$1/health" >/dev/null; do sleep 2; done
  echo "up: $1"
}

# Start one replica per GPU per wave: replicas on the same GPU that start
# together race on the free-memory check and fail.
urls=()
for i in $(seq 1 "$N"); do urls+=("http://127.0.0.1:$((30000 + i))"); done
for wave_start in $(seq 1 "$NG" "$N"); do
  wave=()
  for i in $(seq "$wave_start" $((wave_start + NG - 1))); do
    [ "$i" -le "$N" ] || continue
    url=${urls[$((i - 1))]}
    port=$((30000 + i))
    gpu=${GPU_LIST[$(( (i - 1) % NG ))]}
    cname="sglang-replica-${i}"
    wave+=("$url")
    if curl -sf "$url/health" >/dev/null 2>&1; then continue; fi
    sudo docker rm -f "$cname" >/dev/null 2>&1 || true
    sudo docker run -d --gpus "\"device=$gpu\"" \
      --name "$cname" \
      --network host \
      --shm-size 4g \
      -v "$HF_CACHE:/root/.cache/huggingface" \
      "$IMAGE" \
      python -m sglang.launch_server \
        --model-path "$MODEL" --host 127.0.0.1 --port "$port" \
        --mem-fraction-static "${MEM_FRACTION:-$MEM}" --log-level warning \
        --enable-cache-report ${ENGINE_EXTRA_ARGS:-} \
      > "logs/replica${i}.log" 2>&1
  done
  for u in "${wave[@]}"; do wait_healthy "$u"; done
done

# Replace the router. A stale router left on :30000 would answer our health
# check while the new one crashes on bind, so require the port to be free.
scripts/stop.sh router
if ss -ltnH "sport = :30000" | grep -q .; then echo "FAILED: :30000 still in use"; exit 1; fi
sudo docker rm -f sglang-router >/dev/null 2>&1 || true
# ROUTER_SO swaps in a locally built router core (see scripts/build_router.sh).
router_mounts=()
if [ -n "${ROUTER_SO:-}" ]; then
  router_mounts=(-v "$(realpath "$ROUTER_SO"):/opt/sglang/lib/python3.12/site-packages/sglang_router/sglang_router_rs.abi3.so:ro")
fi
sudo docker run -d --name sglang-router \
  --network host \
  "${router_mounts[@]}" \
  "$IMAGE" \
  python -m sglang_router.launch_router --host 127.0.0.1 --port 30000 \
    --policy "$POLICY" --worker-urls "${urls[@]}" ${ROUTER_EXTRA_ARGS:-} \
  > "logs/router_${POLICY}.log" 2>&1
wait_healthy http://127.0.0.1:30000

# Start every policy from empty engine caches.
for u in "${urls[@]}"; do curl -sf -X POST "$u/flush_cache" >/dev/null; done
echo "router up: policy=$POLICY replicas=$N (caches flushed)"
