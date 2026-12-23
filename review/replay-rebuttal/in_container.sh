#!/usr/bin/env bash
# 容器內執行。/src 唯讀；建置與金鑰只在容器內。
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws || exit 1
source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
source install/setup.bash
export PYTHONPATH="/src/review/replay-rebuttal:$PYTHONPATH" PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore
T=/src/review/replay-rebuttal
python3 $T/setup_keys.py || exit 1
run() { local d=$1 name=$2; shift 2; ROS_DOMAIN_ID=$d timeout 110 python3 "$T/$name" "$@" >"/tmp/o.$d" 2>&1; echo "exit=$?" >>"/tmp/o.$d"; }
# F-3 四組對照、F-1、F-2 兩組、P-3，分批平行（各自獨立 ROS_DOMAIN_ID）
run 71 m_f3.py none 10 & run 72 m_f3.py cheap 10 & run 73 m_f3.py expensive 10 & wait
run 76 m_f3.py expensive 30 & run 77 m_f3.py cheap 30 & run 83 m_p3.py & wait
run 81 m_f1.py & run 74 m_f2.py replay & run 75 m_f2.py mitm & wait
for d in 71 72 73 76 77 83 81 74 75; do echo; echo "===== ROS_DOMAIN_ID=$d ====="; grep -v -i -E 'faulthandler|UserWarning|from oqs' "/tmp/o.$d"; done
