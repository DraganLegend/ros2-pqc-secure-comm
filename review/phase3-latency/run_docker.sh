#!/usr/bin/env bash
# 單一入口，於主機執行，適用 Apple Silicon Mac（Docker Desktop）與 Linux。相容 macOS 內建的 bash 3.2。
#   bash review/phase3-latency/run_docker.sh            完整量測，約 5 小時，可中斷後以同一命令續跑
#   bash review/phase3-latency/run_docker.sh --quick    約 7 分鐘，只檢查能否執行，不可當數據
#   其他參數會直接交給 run_matrix.py，例如：overhead、stable、cold、slow、floor
# 結果在 OUT（預設 results/phase3-<架構>，已被 .gitignore 排除）。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ORIGINAL=b15ff2d
ARCH="${ARCH:-$(docker version --format '{{.Server.Arch}}')}"
IMAGE="ros2-pqc-phase3:$ARCH"
OUT="${OUT:-$REPO/results/phase3-$ARCH}"
if [ "${1:-}" = --quick ]; then
  shift
  OUT="$OUT-quick"
  set -- --blocks 1 --count 300 --starts 2 "$@"
fi
mkdir -p "$OUT"
[ -f "$OUT/orig-src.tar" ] || git -C "$REPO" archive -o "$OUT/orig-src.tar" "$ORIGINAL" src
[ -f "$OUT/new-src.tar" ] || git -C "$REPO" archive -o "$OUT/new-src.tar" HEAD src
if [ -z "${SKIP_BUILD:-}" ]; then
  # BUILD_EXTRA：需要 proxy 或自訂 CA 的環境才用；一般 Mac 留空。
  docker build ${BUILD_EXTRA:-} --platform "linux/$ARCH" -t "$IMAGE" -f "$REPO/review/phase3-latency/docker/Dockerfile" \
    "$REPO/review/phase3-latency/docker"
fi
AWAKE=''
if command -v caffeinate >/dev/null 2>&1; then AWAKE='caffeinate -i'; fi  # 避免 Mac 在量測途中睡眠
# 每個容器使用自己的 bridge 網段，避免其他 ROS 2 節點混入。
NET="pqc-p3-$$"
docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
$AWAKE docker run --rm --init --platform "linux/$ARCH" --network "$NET" --cap-add SYS_NICE --shm-size 2g \
  -e TESTS="${TESTS-1}" -e POSTHOC="${POSTHOC:-}" -v "$REPO:/src:ro" -v "$OUT:/out" "$IMAGE" bash /src/review/phase3-latency/in_container.sh "$@"
echo "[phase3] $OUT/stats.txt"
