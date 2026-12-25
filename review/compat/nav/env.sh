# source env.sh plain|secured。plain：沒有保護的對照。secured：照 docs/one_command_zh.md，執行過 pqc_fleet secure 的主機。
D="${ROS2_PQC_DIR:-}"; unset "${!ROS_SECURITY@}" "${!ROS2_PQC@}" FASTRTPS_DEFAULT_PROFILES_FILE RMW_IMPLEMENTATION ROS_LOCALHOST_ONLY ROS_DOMAIN_ID
[ -n "$D" ] && export ROS2_PQC_DIR="$D"  # 預設是 /etc/ros2_pqc
source /opt/ros/humble/setup.bash
source /nav_ws/install/setup.bash
[ "$1" = plain ] && export ROS_SECURITY_ENABLE=false ROS_DOMAIN_ID=9
source /ros2_ws/install/setup.bash
source /usr/share/gazebo/setup.sh
export GAZEBO_MODEL_PATH="/models:$GAZEBO_MODEL_PATH" GAZEBO_MODEL_DATABASE_URI='' TURTLEBOT3_MODEL=waffle
