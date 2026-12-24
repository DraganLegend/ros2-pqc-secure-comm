#!/usr/bin/env bash
# 容器內：載入環境後，在本目錄執行參數指定的命令。
export ROS_SECURITY_ENABLE=false  # 工作區預設要求保護；這裡的測試自行決定
source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONWARNINGS=ignore
cd "$(dirname "${BASH_SOURCE[0]}")" && exec "$@"
