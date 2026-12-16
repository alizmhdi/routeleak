#!/usr/bin/env bash
# One-time setup of a fresh Chameleon CC-Ubuntu22.04-CUDA node (which ships
# without Docker): Docker + NVIDIA container toolkit, the SGLang image the
# earlier results used, a client venv, the model, and the CPU/GPU settings
# latency measurements need. Idempotent; re-run after a reboot to restore the
# CPU/GPU settings.
# Usage: MODEL=Qwen/Qwen2.5-1.5B-Instruct scripts/setup_node.sh
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE=${SGLANG_IMAGE:-lmsysorg/sglang:v0.5.19-cu129}
MODEL=${MODEL:-Qwen/Qwen2.5-1.5B-Instruct}

# Chameleon's default Ubuntu mirror (nova.clouds.archive.ubuntu.com) was
# unreachable in Nov 2026; use the main archive instead.
if grep -q nova.clouds.archive.ubuntu.com /etc/apt/sources.list; then
  sudo sed -i 's|http://nova.clouds.archive.ubuntu.com/ubuntu|http://us.archive.ubuntu.com/ubuntu|g' /etc/apt/sources.list
fi
if ! command -v docker >/dev/null; then
  sudo apt-get update -q
  sudo apt-get install -y -q docker.io python3-venv curl gnupg
fi
if ! command -v nvidia-ctk >/dev/null; then
  curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
    | sudo gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
    | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#' \
    | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list >/dev/null
  sudo apt-get update -q
  sudo apt-get install -y -q nvidia-container-toolkit
  sudo nvidia-ctk runtime configure --runtime=docker
  sudo systemctl restart docker
fi
sudo docker image inspect "$IMAGE" >/dev/null 2>&1 || sudo docker pull -q "$IMAGE"
echo "docker GPU check: $(sudo docker run --rm --gpus all "$IMAGE" nvidia-smi -L | grep -m1 '^GPU')"

# Client venv for the experiment scripts, and the model pre-fetched into the
# HF cache that launch.sh mounts into the replica containers.
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q httpx numpy huggingface_hub
.venv/bin/python -c "from huggingface_hub import snapshot_download as s; print('model at', s('$MODEL'))"

# Latency hygiene: performance governor, no idle states deeper than C1,
# GPU persistence mode.
shopt -s nullglob
for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do echo performance | sudo tee "$f" >/dev/null; done
for f in /sys/devices/system/cpu/cpu*/cpuidle/state[2-9]/disable; do echo 1 | sudo tee "$f" >/dev/null; done
sudo nvidia-smi -pm 1 >/dev/null
echo "setup done"
