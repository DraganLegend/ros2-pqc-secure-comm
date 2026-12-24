#!/usr/bin/env bash
# 修正前後 A/B 交替量測的單一入口，於 Linux 主機執行。中斷後用同一命令續跑。
#   AFTER=<修正版 commit> bash review/phase3-latency/run_ab.sh                 穩定期與啟動期都量，各 6 輪，約 1 小時 45 分
#   AFTER=<修正版 commit> bash review/phase3-latency/run_ab.sh --mode stable   只量穩定期；--mode cold 只量啟動期
#   SROS2=1 AFTER=<commit> bash review/phase3-latency/run_ab.sh                 同一版程式，A 不啟用、B 啟用 SROS2
# BEFORE 預設為修正前基準。結果在 OUT（預設 results/ab-<A>-<B>）。量測期間不要在同一台機器跑其他工作。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BEFORE="$(git -C "$REPO" rev-parse --verify "${BEFORE:-8a226d5e988c9ad78277841551fb9f9d36646c59}^{commit}")"
AFTER="$(git -C "$REPO" rev-parse --verify "${AFTER:?請指定 AFTER=<修正版 commit>}^{commit}")"
OUT="${OUT:-$REPO/results/ab-${BEFORE:0:7}-${AFTER:0:7}${SROS2:+-sros2}}"
[ -z "${SROS2:-}" ] || BEFORE="$AFTER"
LABEL="A $BEFORE B $AFTER${SROS2:+ SROS2 A=off B=on}"
IMAGE="ros2-pqc-phase3:$(docker version --format '{{.Server.Arch}}')"
mkdir -p "$OUT"
# 續跑時拒絕換版本，避免兩個版本的數據混在一起。
if [ -f "$OUT/versions.txt" ]; then
  [ "$(cat "$OUT/versions.txt")" = "$LABEL" ] || { echo "$OUT 已有其他版本的結果" >&2; exit 1; }
else
  git -C "$REPO" archive -o "$OUT/A-src.tar" "$BEFORE" src
  git -C "$REPO" archive -o "$OUT/B-src.tar" "$AFTER" src
  echo "$LABEL" > "$OUT/versions.txt"
fi
if [ -z "${SKIP_BUILD:-}" ]; then
  docker build ${BUILD_EXTRA:-} -t "$IMAGE" -f "$REPO/review/phase3-latency/docker/Dockerfile" "$REPO/review/phase3-latency/docker"
fi
# 主機負載：前、中、後都取樣，每 30 秒一列（時間|loadavg|/proc/stat 的 cpu 列|可用記憶體 kB）。
sample() { echo "$(date -u +%FT%TZ)|$(cat /proc/loadavg)|$(grep -m1 '^cpu ' /proc/stat)|$(awk '/MemAvailable/{print $2}' /proc/meminfo)" >> "$OUT/load.log"; }
sample
(while sleep 30; do sample; done) & SAMPLER=$!
NET="pqc-ab-$$"
docker network create "$NET" >/dev/null
trap 'kill "$SAMPLER" 2>/dev/null; sample; docker network rm "$NET" >/dev/null' EXIT
docker run --rm --init --network "$NET" --shm-size 2g -v "$REPO:/src:ro" -v "$OUT:/out" -e "SROS2=${SROS2:-}" "$IMAGE" \
  bash /src/review/phase3-latency/ab_in_container.sh "$@"
echo "[ab] $OUT/ab-stats.txt"
