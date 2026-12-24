#!/usr/bin/env bash
# 在容器內建置兩份工作區（原始 b15ff2d 與目前版本）、產生暫時金鑰、量測、分析。
# /src 唯讀；/out 放結果。金鑰只存在容器內，不寫入 /out。
set -eo pipefail
P3=/src/review/phase3-latency
export ROS_SECURITY_ENABLE=false  # 工作區預設要求保護；這裡的測試自行決定
source /opt/ros/humble/setup.bash
build() {
  [ -f "$1/install/setup.bash" ] && return
  mkdir -p "$1"
  tar xf "$2" -C "$1"
  (cd "$1" && colcon build --symlink-install)
}
build /ws_orig /out/orig-src.tar
build /ws_new /out/new-src.tar
if [ ! -f /ros2_ws/src/keys/signer/mldsa44_private.key ]; then
  mkdir -p /ros2_ws/src
  cp -r /ws_new/src/keys /ros2_ws/src/
  (source /ws_new/install/setup.bash && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite)
fi
[ -n "$TESTS" ] && (cd /ws_new && source install/setup.bash && colcon test --event-handlers console_direct+ && colcon test-result --verbose)
{ uname -srm; nproc; grep -m1 -E 'model name|CPU implementer' /proc/cpuinfo || true
  python3 -c 'import numpy; print("numpy", numpy.__version__)'; git -C /opt/liboqs rev-parse HEAD
  dpkg-query -W ros-humble-fastrtps ros-humble-rmw-fastrtps-cpp ros-humble-rclpy; } | tee /out/environment.txt
# 新版工作區預設讓 topic 留在本機；量測時固定為原本的設定，新舊版才能比較。
export ROS2_PQC_LOCAL_TOPICS=0
# 複製一份再執行，量測途中修改 repo 不會影響結果。
[ -d /p3 ] || cp -r "$P3" /p3
if [ -n "${POSTHOC:-}" ]; then python3 /p3/posthoc.py /out; exit; fi
python3 /p3/run_matrix.py /out/raw "$@" 2>&1 | tee -a /out/matrix.log
python3 /p3/analyze.py /out/raw > /out/stats.txt
echo "完成：結果在 stats.txt"
