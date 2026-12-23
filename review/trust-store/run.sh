#!/usr/bin/env bash
# 於主機執行（先跑過 review/env/setup.sh）。金鑰只存在於 --rm 容器內。
# MATCH 表示觀察到的行為與報告一致，不表示該行為安全。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NET="pqc-trust-$$"
docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --network "$NET" -v "$REPO:/src:ro" "${IMAGE:-ros2-pqc-review:humble}" \
  bash /src/review/trust-store/in_container.sh
