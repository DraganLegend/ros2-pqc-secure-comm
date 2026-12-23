#!/usr/bin/env bash
# 由 run_ab.sh 呼叫。建置 A、B 兩份工作區，各用自己的工具產生暫時金鑰，再交替量測。金鑰不寫入 /out。
set -eo pipefail
source /opt/ros/humble/setup.bash
for v in A B; do
  mkdir -p "/ws_$v"
  tar xf "/out/$v-src.tar" -C "/ws_$v"
  (cd "/ws_$v" && colcon build --symlink-install)
  cp -r "/ws_$v/src/keys" "/keys_$v"
  (source "/ws_$v/install/setup.bash" && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir "/keys_$v" --overwrite)
done
{ uname -srm; nproc; grep -m1 'model name' /proc/cpuinfo || true; grep MemTotal /proc/meminfo
  dpkg-query -W ros-humble-fastrtps ros-humble-rmw-fastrtps-cpp ros-humble-rclpy; } > /out/environment.txt
mkdir -p /p3
cp /src/review/phase3-latency/*.py /p3/
python3 /p3/ab_matrix.py /out/raw "$@" 2>&1 | tee -a /out/matrix.log
python3 /p3/analyze_ab.py /out/raw > /out/ab-stats.txt
