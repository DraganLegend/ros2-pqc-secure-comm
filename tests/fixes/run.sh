#!/usr/bin/env bash
# 主機執行入口。先執行一次 review/env/setup.sh。用法：tests/fixes/run.sh [pytest 參數]
# 每個測試檔使用各自的 ROS_DOMAIN_ID；SROS2 測試會使用 CPU，與規則測試依序執行。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NET="pqc-fixes-$$"
docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --init --network "$NET" --shm-size 512m -v "$REPO:/src:ro" -v "$REPO/tests:/tests:ro" \
  "${IMAGE:-ros2-pqc-review:humble}" bash -c '
set -e
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws
export ROS_SECURITY_ENABLE=false  # 工作區預設要求保護；這裡的測試自行決定
source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 2; }
source install/setup.bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore PQC_REPO=/src PQC_TEST_KEYS=/tmp/test-keys
export ROS_LOCALHOST_ONLY=0  # 設為 1 時 ROS 會忽略下一行指定的傳輸方式
export FASTRTPS_DEFAULT_PROFILES_FILE=/tests/findings/udp_only.xml
ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir $PQC_TEST_KEYS --overwrite >/dev/null 2>&1
cd /tests/fixes; RC=0
for f in test_rules test_nodes test_sros2; do
  ROS_DOMAIN_ID=$((RANDOM % 100 + 1)) python3 -m pytest -v -p no:cacheprovider --tb=short $f.py "$@" || { R=$?; [ $R -eq 5 ] || RC=$R; }
done
exit $RC' bash "$@"
