#!/usr/bin/env bash
# 由 run.sh 呼叫。金鑰只在容器內產生，不寫出。
set -eo pipefail
source /opt/ros/humble/setup.bash
mkdir -p /ws /p3
tar xf /out/src.tar -C /ws
(cd /ws && colcon build --symlink-install)
cp -r /ws/src/keys /keys
(source /ws/install/setup.bash && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /keys --overwrite)
cp /harness/*.py /p3/
mv /p3/node_host.py /p3/node_host_original.py
cp /mine/node_host.py /mine/clock_matrix.py /p3/
P3_WS_NEW=/ws P3_KEYS=/keys python3 /p3/clock_matrix.py /out/raw "$@" 2>&1 | tee -a /out/matrix.log
