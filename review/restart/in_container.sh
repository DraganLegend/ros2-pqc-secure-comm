#!/usr/bin/env bash
if [ ! -f /tmp/clock_shim.so ]; then   # 同一容器內第二次執行時不必重建
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws || exit 1
source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
source install/setup.bash
ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite >/dev/null 2>&1 || exit 1
gcc -shared -fPIC -O2 -o /tmp/clock_shim.so /src/review/restart/clock_shim.c || exit 1
fi
source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash; cd /ros2_ws
export PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore
D=${DOMAIN_BASE:-10}
one() { ROS_DOMAIN_ID=$2 timeout 120 python3 /src/review/restart/scenarios.py "$1" >"/tmp/out-$1" 2>&1; echo "exit=$?" >>"/tmp/out-$1"; }
batch() {  # 一批同時執行，全部結束後依序印出
  for s in "$@"; do D=$((D + 1)); one "$s" $D & done; wait
  for s in "$@"; do echo "[$s]"; cat "/tmp/out-$s"; done
}
if [ $# -gt 0 ]; then batch "$@"; exit; fi
batch r2a r2a2                         # 重啟時間敏感，只兩個同時跑
batch r2b r2a3
batch r8a r8b r8c
batch r8d r8e
batch r1a r1b r1c r1d r1e
batch r1f r2c r2d r2e r2f
batch r3a r3b r3c r4
batch r5 r6a r7
batch r6b                              # 看整個容器的 /dev/shm，單獨執行
