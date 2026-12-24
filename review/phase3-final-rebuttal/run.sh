#!/usr/bin/env bash
# 用法：run.sh <結果目錄> [輪數 8] [每次筆數 6000]。需要 ros2-pqc-phase3 映像（見 phase3-latency/run_ab.sh）。
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$1"; OUT="$(cd "$1" && pwd)"
git -C "$HERE/../.." archive -o "$OUT/src.tar" 309e8cb src
docker run --rm --init --shm-size 2g -v "$HERE:/mine:ro" -v "$HERE/../phase3-latency:/harness:ro" -v "$OUT:/out" \
  "ros2-pqc-phase3:$(docker version --format '{{.Server.Arch}}')" bash /mine/in_container.sh "${2:-8}" "${3:-6000}"
