#!/usr/bin/env bash
# 於主機執行：在審查映像內跑 check_workspace.sh。BENCH_MODES='' 可略過 benchmark。
# 每次使用專屬的 docker network：同一個 bridge 上 ROS_DOMAIN_ID 相同的容器會互相收到訊息，
# 兩組不同金鑰的 signer 會使 verifier 回報 SIG_INVALID（2026-12-23 實際發生過）。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NET="pqc-review-$$"
docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --network "$NET" -e BENCH_MODES="${BENCH_MODES-plain app_sig}" \
  -v "$REPO:/src:ro" "${IMAGE:-ros2-pqc-review:humble}" bash /src/review/env/check_workspace.sh
