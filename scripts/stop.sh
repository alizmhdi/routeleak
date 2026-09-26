#!/usr/bin/env bash
# Stops the router and all SGLang replica containers.
# Usage: scripts/stop.sh [router|all]   (default: all)
set -e

stop_container() {
  sudo docker rm -f "$1" >/dev/null 2>&1 || true
}

stop_container sglang-router

if [ "${1:-all}" = all ]; then
  for i in $(seq 1 8); do
    stop_container "sglang-replica-${i}"
  done
fi

# Wait for ports to free up
for _ in $(seq 1 15); do
  ss -ltnH "sport = :30000" | grep -q . || break
  sleep 1
done
exit 0
