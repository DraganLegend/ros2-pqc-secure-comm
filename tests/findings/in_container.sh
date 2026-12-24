#!/usr/bin/env bash
# 容器內執行。/src 為唯讀的 repo；建置、金鑰與暫存檔只存在於容器內。
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws || exit 2
export ROS_SECURITY_ENABLE=false  # 工作區預設要求保護；這裡的測試自行決定
source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 2; }
source install/setup.bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore PQC_REPO=/src PQC_TEST_KEYS=/tmp/test-keys
export ROS_LOCALHOST_ONLY=0   # 設為 1 時 ROS 會忽略下一行指定的傳輸方式，重新使用共享記憶體
export FASTRTPS_DEFAULT_PROFILES_FILE=/tests/udp_only.xml   # 避開 kill -9 後共享記憶體傳輸卡住（P1-29）
ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir $PQC_TEST_KEYS --overwrite >/dev/null 2>&1 || exit 2
python3 /tests/run_all.py "$@"
RC=$?
if [ -n "${EXISTING_TESTS:-}" ]; then
  echo; echo '===== 既有測試（colcon test） ====='
  colcon test --event-handlers console_direct+ 2>&1 | grep -E ' passed| failed|no tests ran'
  colcon test-result --verbose
fi
exit $RC
