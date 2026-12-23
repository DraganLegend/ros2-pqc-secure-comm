#!/usr/bin/env bash
# 主機端入口。先執行 review/env/setup.sh 建立映像。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NET="pqc-replay-$$"
docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --network "$NET" -v "$REPO:/src:ro" "${IMAGE:-ros2-pqc-review:humble}" bash /src/review/replay/in_container.sh
