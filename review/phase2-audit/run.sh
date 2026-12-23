#!/usr/bin/env bash
# 主機執行。用法：run.sh TARGET輸出目錄 模式...；TARGET 是待查核 commit 的工作目錄（唯讀掛載）。
#   run.sh <target> <out> baseline 3 | causal | （TRANSPORT=default 改用預設共享記憶體傳輸）
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; TARGET="$(cd "$1" && pwd)"; mkdir -p "$2"; OUT="$(cd "$2" && pwd)"; shift 2
NET="pqc-audit-$$"; docker network create "$NET" >/dev/null; trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --init --network "$NET" --shm-size 1g -e TRANSPORT="${TRANSPORT:-}" -e ONLY="${ONLY:-.}" \
  -v "$TARGET:/src:ro" -v "$TARGET/tests/findings:/tests:ro" -v "$HERE:/audit:ro" -v "$OUT:/out" ros2-pqc-findings:humble \
  bash -c 'source /opt/ros/humble/setup.bash; exec python3 -B /audit/audit.py "$@"' _ "$@"
