#!/usr/bin/env bash
# 容器內執行。用法：in_container.sh cause | rate <每工作次數>
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws || exit 1
source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
source install/setup.bash
gcc -shared -fPIC -O2 -o /tmp/shim.so /src/review/n01-rebuttal/shim.c -ldl || exit 1
ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /tmp/keys --overwrite >/dev/null 2>&1 || exit 1
export PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore
P="python3 /src/review/n01-rebuttal/probe.py"; D=0
job() { D=$((D+1)); ( ROS_DOMAIN_ID=$D "$@" >/tmp/j$D 2>&1 || echo "FAILED rc=$?: $*" >>/tmp/j$D ) & while [ "$(jobs -rp | wc -l)" -ge 4 ]; do sleep .2; done; }
if [ "$1" = cause ]; then
  for k in plain verifier signer; do
    job env N01_TRIGGER_US=0 $P $k TERM msg 8
    job env N01_SHUTDOWN_US=50000 $P $k TERM msg 8
    job env N01_TRIGGER_US=50000 $P $k TERM msg 8
  done
  job env N01_SHUTDOWN_US=50000 $P verifier TERM again 5
  job env N01_SHUTDOWN_US=50000 $P verifier TERM none 2
  job env N01_SHUTDOWN_US=50000 $P verifier INT msg 5
else
  for k in verifier plain; do job $P $k TERM msg $2 0.5; job env N01_TRIGGER_US=0 $P $k TERM msg $2 0.5; done
fi
wait
for i in $(seq $D); do grep -v faulthandler /tmp/j$i; done
