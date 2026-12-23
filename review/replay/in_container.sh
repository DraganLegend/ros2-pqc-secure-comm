#!/usr/bin/env bash
# 容器內執行。/src 唯讀；建置產物與金鑰只在容器內，容器結束即消失。
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws || exit 1
source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
source install/setup.bash
export PYTHONPATH="/src/review/replay:$PYTHONPATH" PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore
T=/src/review/replay
python3 $T/setup_keys.py || exit 1
run() { local d=$1 name=$2; shift 2; ROS_DOMAIN_ID=$d timeout 100 python3 "$T/$name.py" >"/tmp/$name.$d.log" 2>&1; echo "exit=$?" >>"/tmp/$name.$d.log"; }
run 51 t1_window_unit & run 52 t2_verifier_live & run 53 t3_signer_overflow & run 54 t4_scope & wait
run 61 t6_bench_shift & run 62 t6_bench_shift & wait
run 63 t6_bench_shift & run 64 t6_bench_shift & wait
run 55 t5_reorder_attack   # 對 CPU 負載敏感，單獨執行
for f in /tmp/t[1-6]_*.log; do echo; echo "===== $(basename "$f" .log) ====="; cat "$f"; done
