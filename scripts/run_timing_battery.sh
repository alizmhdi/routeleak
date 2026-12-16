#!/usr/bin/env bash
# End-to-end timing battery for the five routers, three independent runs per experiment
# (seeds 1-3), distinct salts unless noted, /v1/completions, attacker sees only its own
# latency. Usage:  scripts/run_timing_battery.sh <router>...   router in
#   sglang | vllm | smg  : router process in front of standalone vLLM engines :8001/:8002
#   aibrix               : AIBrix gateway (kind, :8888) -> forwarding pods -> engines :8001/:8002
#   ray                  : Ray Serve app with its own two vLLM replicas (scripts/launch_rayserve.sh)
# Per router, prefix-affine policy: cache-hit oracle without salt (K=12, 60 trials) and with
# distinct salts (40), activity (60 rounds), K=10 identification (40 trials), prime-only
# control (40), and identification with real public role prompts as candidates
# (results/inputs/role_prompts.json, 40). Non-affine control policy: activity and identification. SGLang and vLLM also
# rerun the victim-concurrency sweep (1/2/4 workers, 30 rounds) and background traffic
# (4 workers, 40 rounds). Existing result files are skipped, so runs can be resumed.
# Routers that start quickly get a fresh process per run; the script refuses busy ports and
# checks that the router it started owns the port.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
PY=$ROOT/.venv/bin/python
OUT=$ROOT/results/timing; mkdir -p $OUT logs
E1=http://127.0.0.1:8001; E2=http://127.0.0.1:8002
SEEDS=${SEEDS:-"1 2 3"}
busy() { ss -ltn | grep -q ":$1\b"; }
owner() { ss -ltnp | grep ":$1\b" | grep -o "pid=[0-9]*" | cut -d= -f2 | head -1; }
have() { [ -s "$1" ] && grep -q -E '"summary"|"top1_accuracy"' "$1"; }
log() { echo "$(date +%T) $*"; }

RP=""; URL=""; HDR=(); MET=()
trap '[ -n "$RP" ] && kill $RP 2>/dev/null' EXIT

policies() {  # prefix-affine, control
  case $1 in
    sglang|vllm|smg) echo "cache_aware round_robin" ;;
    aibrix) echo "prefix-cache random" ;;
    ray) echo "prefix default" ;;
  esac
}

up() {  # $1 kind $2 policy : make the router reachable at $URL
  local kind=$1 pol=$2
  HDR=(); MET=(--metrics "$E1/metrics,$E2/metrics"); URL=http://127.0.0.1:9203
  case $kind in
    sglang|vllm|smg)
      for p in 9203 29021; do busy $p && { log "port $p busy; abort"; exit 1; }; done
      case $kind in
        sglang) $PY -m sglang_router.launch_router --worker-urls $E1 $E2 --policy $pol \
                  --host 127.0.0.1 --port 9203 --prometheus-port 29021 \
                  --worker-startup-timeout-secs 120 > logs/battery_router.log 2>&1 & ;;
        vllm)   .venv-vllmrouter/bin/vllm-router --worker-urls $E1 $E2 --policy $pol \
                  --host 127.0.0.1 --port 9203 --prometheus-port 29021 \
                  --worker-startup-timeout-secs 120 > logs/battery_router.log 2>&1 & ;;
        smg)    ./smg_stock launch --worker-urls $E1 $E2 --policy $pol \
                  --host 127.0.0.1 --port 9203 --prometheus-port 29021 > logs/battery_router.log 2>&1 & ;;
      esac
      RP=$!
      for i in $(seq 1 120); do curl -sf $URL/v1/models >/dev/null 2>&1 && break; sleep 1; done
      kill -0 $RP 2>/dev/null || { log "$kind router died"; exit 1; }
      [ "$(owner 9203)" = "$RP" ] || { log "9203 not owned by our $kind router $RP"; exit 1; } ;;
    aibrix)
      URL=${AIBRIX_URL:-http://127.0.0.1:8888}; HDR=(--header "routing-strategy: $pol")
      curl -sf -H "routing-strategy: $pol" -H "content-type: application/json" \
        -d '{"model":"qwen","prompt":"ping","max_tokens":1}' $URL/v1/completions >/dev/null \
        || { log "aibrix gateway not serving qwen"; exit 1; } ;;
    ray)
      URL=http://127.0.0.1:8000; MET=()
      curl -sf $URL/v1/models >/dev/null 2>&1 || { log "ray app not up"; exit 1; } ;;
  esac
}

down() {
  [ -z "$RP" ] && return
  kill $RP 2>/dev/null
  for i in $(seq 1 30); do busy 9203 || busy 29021 || break; sleep 1; done
  busy 9203 && { log "router $RP did not release 9203"; exit 1; }
  RP=""
}

oracle() {  # $1 out file, rest: activity_oracle args
  local f=$1; shift
  have $f && return
  $PY routeleak/activity_oracle.py --url $URL --model qwen "${MET[@]}" "${HDR[@]}" "$@" --out $f > /dev/null \
    || log "FAILED $f"
}
cachehit() {  # $1 out file, rest: full_attack args
  local f=$1; shift
  have $f && return
  $PY routeleak/full_attack.py --url $URL --model qwen --endpoint completions --candidates 12 \
    --words 600 --gap 0.2 "${HDR[@]}" "$@" > $f.tmp && mv $f.tmp $f || log "FAILED $f"
}

battery() {  # $1 kind
  local kind=$1 pols aff ctl b
  pols=($(policies $kind)); aff=${pols[0]}; ctl=${pols[1]}
  # Ray restarts take minutes: one app per policy. Others: fresh router per seed.
  for pol in $aff $ctl; do
    [ $kind = ray ] && { .venv/bin/ray stop >/dev/null 2>&1; sleep 3; GPU_MEM=0.6 bash scripts/launch_rayserve.sh $pol 2 1 >> logs/battery_ray_launch.log 2>&1 || { log "ray $pol launch failed"; exit 1; }; }
    for s in $SEEDS; do
      b=$OUT/${kind}_${pol}
      up $kind $pol
      if [ $pol = $aff ]; then
        cachehit ${b}_cachehit_nosalt_s$s.json --trials 60 --seed $s --tag "$kind-$pol-nosalt-s$s"
        cachehit ${b}_cachehit_salt_s$s.json --trials 40 --seed $s --salt --tag "$kind-$pol-salt-s$s"
      fi
      oracle ${b}_activity_s$s.json --mode activity --rounds 60 --seed $s --tag "$kind-$pol-s$s"
      oracle ${b}_membership_s$s.json --mode membership --rounds 40 --candidates 10 --seed $s --tag "$kind-$pol-s$s"
      if [ $pol = $aff ]; then
        oracle ${b}_primeonly_s$s.json --mode membership --rounds 40 --candidates 10 --no-victim-load --seed $s --tag "$kind-$pol-prime-s$s"
        oracle ${b}_membershipreal_s$s.json --mode membership --rounds 40 --candidates 10 --candidate-file results/inputs/role_prompts.json --seed $s --tag "$kind-$pol-real-s$s"
        if [ $kind = sglang ] || [ $kind = vllm ]; then
          for vc in 1 2 4; do
            oracle ${b}_sens_vc${vc}_s$s.json --mode activity --rounds 30 --victim-conc $vc --seed $s --tag "$kind-$pol-vc$vc-s$s"
          done
          oracle ${b}_noise_s$s.json --mode activity --rounds 40 --noise-conc 4 --seed $s --tag "$kind-$pol-noise-s$s"
        fi
      fi
      down
      log "$kind $pol seed $s done"
    done
  done
  [ $kind = ray ] && .venv/bin/ray stop >/dev/null 2>&1
  log "$kind battery done"
}

for kind in "$@"; do battery $kind; done
log BATTERY_DONE "$@"
