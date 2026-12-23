#!/usr/bin/env bash
# 主機入口。先執行 review/env/setup.sh 建立映像。自建專屬 docker network。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NET="pqc-reb-$$"; docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --init --network "$NET" --shm-size 512m -v "$REPO:/src:ro" \
  "${IMAGE:-ros2-pqc-review:humble}" bash /src/review/replay-rebuttal/in_container.sh
