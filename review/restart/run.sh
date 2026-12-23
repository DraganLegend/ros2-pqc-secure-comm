#!/usr/bin/env bash
# 主機執行。先跑過 review/env/setup.sh。用法：review/restart/run.sh [情境...]，預設全部。
# repo 唯讀掛載；建置、金鑰與紀錄都留在容器內。每個情境使用自己的 ROS_DOMAIN_ID。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NET="pqc-restart-$$"
docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --init --network "$NET" --shm-size 512m -v "$REPO:/src:ro" \
  "${IMAGE:-ros2-pqc-review:humble}" bash /src/review/restart/in_container.sh "$@"
