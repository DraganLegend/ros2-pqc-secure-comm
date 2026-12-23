#!/usr/bin/env bash
# 主機執行。先跑 review/env/setup.sh。每個情境各用一個 --network none 的容器，因此彼此隔離。
# 用法：review/ttl-clock/run.sh [情境...]；不帶參數則全部執行（同時最多 3 個）。
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
OUT="$(mktemp -d)"; export HERE OUT
docker build -q --network host --build-arg http_proxy="${HTTP_PROXY:-}" --build-arg https_proxy="${HTTPS_PROXY:-}" \
  -t ros2-pqc-ttl:humble -f "$HERE/Dockerfile" "$REPO/src" >"$OUT/build.log" 2>&1 || { cat "$OUT/build.log"; exit 1; }
[ $# -gt 0 ] || set -- boundary control skew ttlmax reorder rollback forward simparam simsigner rawstale ttlparam
one() {
  local cmd="python3 /t/e2e.py /tmp/keys $1"; [ "$1" = boundary ] && cmd='python3 /t/boundary_checks.py /tmp/keys'
  docker run --rm --network none -v "$HERE:/t:ro" ros2-pqc-ttl:humble bash -c "
    source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash
    ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /tmp/keys --overwrite >/dev/null 2>&1
    timeout -k 5 100 $cmd" >"$OUT/$1.log" 2>&1
  echo "exit=$?" >>"$OUT/$1.log"
}
export -f one
printf '%s\n' "$@" | xargs -P 3 -I{} bash -c 'one {}'
for s in "$@"; do echo "===== $s ====="; grep -vE 'UserWarning|warnings.warn|oqs-python|from oqs.oqs import|Publisher already registered' "$OUT/$s.log"; done
! grep -L '^exit=0$' "$OUT"/*.log | grep -v build.log
