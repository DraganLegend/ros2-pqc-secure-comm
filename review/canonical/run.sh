#!/usr/bin/env bash
# 主機端執行。需先執行 review/env/setup.sh。用法：review/canonical/run.sh [輸出目錄]
# 單一容器建置一次，之後各測試以不同 ROS_DOMAIN_ID 平行執行。金鑰只存在容器內。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT="${1:-$(mktemp -d)}"; mkdir -p "$OUT"
ID="pqc-canonical-$$"
docker network create "$ID" >/dev/null
docker run -d --rm --name "$ID" --network "$ID" -v "$REPO:/src:ro" ros2-pqc-review:humble sleep 3600 >/dev/null
trap 'docker stop -t 1 "$ID" >/dev/null; docker network rm "$ID" >/dev/null' EXIT
docker exec "$ID" bash -c 'mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws && source /opt/ros/humble/setup.bash \
  && colcon build --symlink-install && source install/setup.bash \
  && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite' >"$OUT/build.txt" 2>&1
t() { # 名稱 domain 腳本 參數...
  local name=$1 dom=$2; shift 2
  docker exec -e ROS_DOMAIN_ID="$dom" -e PYTHONWARNINGS=ignore -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUNBUFFERED=1 "$ID" bash -c \
    'source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash; cd /tmp; timeout 170 python3 /src/review/canonical/"$@"' _ "$@" >"$OUT/$name.txt" 2>&1 \
    && echo "exit=0 $name" || echo "exit=$? $name"
}
t t1_encoding 51 t1_encoding.py 20261223 &
t t5_mutation 52 t5_mutation.py &
t t4_binding 53 t4_binding.py &
wait
t t2_verifier 54 t2_verifier.py &
t t3_lengths 55 t3_cdr_fuzz.py 1 0 lengths &
t t3_fuzz_a 56 t3_cdr_fuzz.py 20261223 45 fuzz &
t t3_fuzz_b 57 t3_cdr_fuzz.py 20261224 45 fuzz &
t t6_wedge 58 t6_wedge.py &
wait
t t7_1x1 59 t7_empty_isolation.py 1 1 &
t t7_1x50 60 t7_empty_isolation.py 1 50 &
t t7_10x50 61 t7_empty_isolation.py 10 50 &
wait
docker exec "$ID" bash -c 'for f in /tmp/t[2-7]*.log; do echo "== $f"; sort "$f" | uniq -c | sort -rn | head -15 | cut -c1-300; done' >"$OUT/node_logs.txt" 2>&1
echo "output: $OUT"
