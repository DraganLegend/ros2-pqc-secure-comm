#!/usr/bin/env bash
# 主機執行，需先跑過 review/env/setup.sh。用法：run.sh cause | run.sh rate 150
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"; NET="pqc-n01-$$"
docker network create "$NET" >/dev/null; trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --init --network "$NET" --shm-size 512m -v "$REPO:/src:ro" ros2-pqc-review:humble bash /src/review/n01-rebuttal/in_container.sh "$@"
