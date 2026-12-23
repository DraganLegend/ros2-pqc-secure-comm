#!/usr/bin/env bash
# 主機入口，約 1 分鐘。先執行 review/env/setup.sh 建立映像。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NET="pqc-p1-$$"; docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --init --network "$NET" --shm-size 512m -e SKIP_KEYS -v "$REPO:/src:ro" \
  "${IMAGE:-ros2-pqc-review:humble}" bash /src/review/phase1-check/in_container.sh
