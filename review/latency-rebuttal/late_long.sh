#!/usr/bin/env bash
# 主機端執行：late_join.py 的加長觀察版（每次 4.5 秒），三組平行。輸出到 stdout。
cd "$(dirname "$0")/../.." && N=late-long; docker network create $N >/dev/null
docker run -d --rm --name $N --network $N -v $PWD:/src:ro ros2-pqc-review:humble sleep 1500 >/dev/null
docker exec $N bash -c 'mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws && source /opt/ros/humble/setup.bash && colcon build --symlink-install && source install/setup.bash && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite' >/dev/null 2>&1
docker exec $N bash -c "sed -e 's/spin(1.9 + r % 7 \* .007)/T0 = time.perf_counter_ns() \/ 1e6; spin(4.5 + r % 7 * .007)/' -e \"s/print(r, 'n', len(ev),/print(r, 'n', len(ev), '首事件距啟動', round(ev[0][0] - T0) if ev else None, 'ms 首尾seq', ev and (ev[0][1], ev[-1][1]),/\" /src/review/latency-rebuttal/late_join.py > /tmp/ll.py"
for d in 31 32 33; do docker exec -e ROS_DOMAIN_ID=$d -e PYTHONWARNINGS=ignore $N bash -c "source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash; cd /tmp; python3 ll.py 20 /tmp/ll$d.csv" 2>&1 | grep -v faulth & done; wait
docker stop -t 1 $N >/dev/null; docker network rm $N >/dev/null
