#!/usr/bin/env bash
# 容器內執行。建置與金鑰只留在容器內。
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws || exit 1
source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
source install/setup.bash
T=/src/review/phase1-check
export PYTHONPATH="$T:$PYTHONPATH" PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore
python3 -c 'from reb_common import setup_keys; setup_keys()' >/dev/null 2>&1 || exit 1
run() { local d=$1; shift; ROS_DOMAIN_ID=$d timeout 100 python3 $T/check.py "$@" >/tmp/o.$d 2>&1; echo "exit=$?" >>/tmp/o.$d; }
[ -n "${SKIP_KEYS:-}" ] || run 41 keys &
FASTRTPS_DEFAULT_PROFILES_FILE=$T/udp_only.xml run 42 reorder_restart 10 & wait
run 43 reorder_control 20 & run 44 reorder_flood 20 & wait
for d in 41 42 43 44; do [ -f /tmp/o.$d ] || continue; echo "== $d"; grep -vE 'faulthandler|UserWarning|from oqs|^wrote' /tmp/o.$d; done
