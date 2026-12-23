#!/usr/bin/env bash
# 主機端執行，需已有 ros2-pqc-review:humble 映像。用法：run.sh <原報告 review/latency 目錄> <輸出目錄>。約 6 分鐘。
# 原報告目錄可用：git archive origin/claude/project-thread-3bdtlh review/latency | tar x -C <暫存目錄>
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"; LAT=$1; O=$2; mkdir -p "$O"; ID="lat-rebut-$$"; P=/src/review/latency-rebuttal
docker network create "$ID" >/dev/null
docker run -d --rm --name "$ID" --network "$ID" -v "$REPO:/src:ro" ros2-pqc-review:humble sleep 3600 >/dev/null
trap 'docker stop -t 1 "$ID" >/dev/null; docker network rm "$ID" >/dev/null' EXIT
docker exec "$ID" mkdir -p /tmp/mp; docker cp -q "$LAT/ack10.xml" "$ID:/tmp/mp/"; docker cp -q "$LAT/ack200.xml" "$ID:/tmp/mp/"
docker exec "$ID" bash -c "source /opt/ros/humble/setup.bash; cmake -DCMAKE_BUILD_TYPE=Release -S $P/cpp -B /tmp/mp/build && cmake --build /tmp/mp/build
  mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws && colcon build --symlink-install && source install/setup.bash \
  && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite" >"$O/build.txt" 2>&1
x(){ docker exec -e ROS_DOMAIN_ID="$1" -e PYTHONWARNINGS=ignore "$ID" bash -c 'source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash; cd /tmp; python3 "$@" 2>&1 | grep -v faulth' _ "${@:2}"; }
x 1 $P/match_matrix.py /tmp/m1.csv 1 25 imm20hz both20hz ack10 ack200 &
x 2 $P/match_matrix.py /tmp/m2.csv 2 25 imm20hz both20hz ack10 ack200 &
x 3 $P/match_matrix.py /tmp/m3.csv 3 33 imm5hz imm100hz single &
wait
for i in 1 2 3; do docker cp -q "$ID:/tmp/m$i.csv" "$O/match_$i.csv"; done
x 11 $P/late_join.py 30 /tmp/late.csv >"$O/late_join.txt" & x 12 $P/runner_feed.py >"$O/runner_feed.txt" & x 13 $P/chain.py stall >"$O/chain_stall.txt" & wait
x 14 $P/first_op.py >"$O/first_op.txt"; x 15 $P/chain.py load >"$O/chain_load.txt"
python3 "$REPO/review/latency-rebuttal/match_stats.py" "$O"/match_*.csv >"$O/match_stats.txt"
python3 "$REPO/review/latency-rebuttal/recompute.py" "$LAT/data" "$REPO" >"$O/recompute.txt"
