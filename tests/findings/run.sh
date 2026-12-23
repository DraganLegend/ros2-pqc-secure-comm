#!/usr/bin/env bash
# 主機執行入口。先執行一次 review/env/setup.sh 建立基底映像。
#   tests/findings/run.sh                          全部測試各一次
#   tests/findings/run.sh --repeat 5 -k 'p1_0[2-7]'  只跑部分，重複 5 次
#   EXISTING_TESTS=1 tests/findings/run.sh         最後另跑產品既有測試
#   PRODUCT=/path/to/other/checkout tests/findings/run.sh   以同一組測試檢查另一份產品程式碼
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PRODUCT="${PRODUCT:-$(cd "$HERE/../.." && pwd)}"
BASE="${BASE:-ros2-pqc-review:humble}"
IMAGE=ros2-pqc-findings:humble
# 只多安裝 scripts/run_and_plot_benchmark.py 需要的套件，放在獨立目錄，不影響 ROS 的 numpy。
docker build -q --network host --build-arg HTTPS_PROXY="${HTTPS_PROXY:-}" -t "$IMAGE" - >/dev/null <<DOCKER
FROM $BASE
RUN pip3 install --no-cache-dir --target /opt/plotlibs pandas==2.2.3 matplotlib==3.9.4
DOCKER
NET="pqc-findings-$$"
docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
RC=0
docker run --rm --init --network "$NET" --shm-size 512m -e EXISTING_TESTS="${EXISTING_TESTS:-}" \
  -v "$PRODUCT:/src:ro" -v "$HERE:/tests:ro" "$IMAGE" bash /tests/in_container.sh "$@" || RC=$?
exit $RC
