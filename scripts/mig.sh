#!/usr/bin/env bash
# Usage: scripts/mig.sh up [profile ...] | list | down
#   up:   enable MIG on GPU 0 and create one GPU + compute instance per profile
#         (default: two 3g.20gb = two hardware-isolated replicas on an
#         A100-40GB; list profiles largest first). Prints the MIG UUIDs.
#   list: print the current MIG UUIDs, space-separated.
#   down: destroy all instances and disable MIG. Run it when done.
# Pass the UUIDs to launch.sh:  GPUS="$(scripts/mig.sh list)" scripts/launch.sh ...
# Stop all replicas (scripts/stop.sh) before up/down: the mode switch resets the GPU.
set -euo pipefail

list() { nvidia-smi -L | grep -o 'MIG-[0-9a-f-]*' | paste -sd' ' - || true; }
mode() { nvidia-smi -i 0 --query-gpu=mig.mode.current --format=csv,noheader; }

set_mode() {  # 0|1
  local want; want=$([ "$1" = 1 ] && echo Enabled || echo Disabled)
  sudo nvidia-smi -i 0 -mig "$1" >/dev/null 2>&1 || true
  if [ "$(mode)" != "$want" ]; then
    # The switch only takes effect after a GPU reset, which nvidia-persistenced
    # and the unused display modules (nvidia_drm, nvidia_modeset) block on the
    # Chameleon CC-Ubuntu22.04-CUDA image. Release them, reset, restore UVM.
    sudo systemctl stop nvidia-persistenced 2>/dev/null || true
    sudo rmmod nvidia_drm nvidia_modeset nvidia_uvm 2>/dev/null || true
    sudo nvidia-smi -i 0 -r >/dev/null 2>&1 || true
    sudo modprobe nvidia_uvm
    sudo systemctl start nvidia-persistenced 2>/dev/null || true
    sudo nvidia-smi -pm 1 >/dev/null
  fi
  [ "$(mode)" = "$want" ] || {
    echo "MIG mode is '$(mode)', wanted '$want': stop GPU processes (scripts/stop.sh) or reboot" >&2
    exit 1
  }
}

case "${1:-list}" in
  up)
    shift
    profiles=("$@")
    [ ${#profiles[@]} -gt 0 ] || profiles=(3g.20gb 3g.20gb)
    set_mode 1
    if [ -z "$(list)" ]; then
      sudo nvidia-smi mig -i 0 -cgi "$(IFS=,; echo "${profiles[*]}")" -C >/dev/null
    fi
    list
    ;;
  list)
    list
    ;;
  down)
    sudo nvidia-smi mig -i 0 -dci >/dev/null 2>&1 || true
    sudo nvidia-smi mig -i 0 -dgi >/dev/null 2>&1 || true
    set_mode 0
    echo "MIG disabled" >&2
    ;;
  *)
    echo "usage: $0 up [profile ...] | list | down" >&2; exit 1
    ;;
esac
