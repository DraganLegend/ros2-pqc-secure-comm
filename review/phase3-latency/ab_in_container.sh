#!/usr/bin/env bash
# 由 run_ab.sh 呼叫。建置 A、B 兩份工作區，各用自己的工具產生暫時金鑰，再交替量測。金鑰不寫入 /out。
set -eo pipefail
export ROS_SECURITY_ENABLE=false  # 工作區預設要求保護；這裡的測試自行決定
source /opt/ros/humble/setup.bash
# SROS2 比較的兩版是同一份安裝，只建置一次。
for v in A ${SROS2:-B}; do
  [ "$v" != 1 ] || continue
  mkdir -p "/ws_$v"
  tar xf "/out/$v-src.tar" -C "/ws_$v"
  (cd "/ws_$v" && colcon build --symlink-install)
  cp -r "/ws_$v/src/keys" "/keys_$v"
  (source "/ws_$v/install/setup.bash" && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir "/keys_$v" --overwrite)
done
{ uname -srm; nproc; grep -m1 'model name' /proc/cpuinfo || true; grep MemTotal /proc/meminfo
  dpkg-query -W ros-humble-fastrtps ros-humble-rmw-fastrtps-cpp ros-humble-rclpy; } > /out/environment.txt
{ echo "ROS_HOME 所在檔案系統：$(df -T /var/tmp | tail -1)"
  python3 -c "
import os, time
t = []
for _ in range(200):
    with open('/var/tmp/fsync-probe', 'w') as f:
        f.write('1' * 19); f.flush(); b = time.perf_counter(); os.fsync(f.fileno()); t.append(time.perf_counter() - b)
t.sort(); print(f'fsync ms：中位 {t[100]*1e3:.3f} p99 {t[197]*1e3:.3f} 最大 {t[-1]*1e3:.3f}')"; } >> /out/environment.txt
# 新版工作區預設讓 topic 留在本機；量測時固定為原本的設定，新舊版才能比較。
export ROS2_PQC_LOCAL_TOPICS=0
mkdir -p /p3
cp /src/review/phase3-latency/*.py /p3/
cp /src/review/phase3-latency/sros2_bench_policy.xml /p3/
if [ -n "$SROS2" ]; then
  source /ws_A/install/setup.bash
  python3 /p3/sros2_ab.py keystore /ws_A
  python3 /p3/sros2_ab.py check /out/sros2-check-before.json
  python3 /p3/ab_matrix.py /out/raw --sros2 "$@" 2>&1 | tee -a /out/matrix.log
  python3 /p3/sros2_ab.py check /out/sros2-check-after.json
  echo 'A＝不啟用 SROS2，B＝啟用 SROS2，程式版本相同。下文的「修正後」一律指 B。' > /out/ab-stats.txt
else
  python3 /p3/ab_matrix.py /out/raw "$@" 2>&1 | tee -a /out/matrix.log
  : > /out/ab-stats.txt
fi
python3 /p3/analyze_ab.py /out/raw >> /out/ab-stats.txt
