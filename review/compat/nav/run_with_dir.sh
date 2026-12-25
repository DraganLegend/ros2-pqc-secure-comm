# try2.sh NAME DIR goals...   ROS2_PQC_DIR in DIR
export ROS2_PQC_DIR=$2; source /compat/nav/env.sh secured; mkdir -p /out/nav-$1; cd /out/nav-$1
export ROS2_PQC_DIR=$2
env | grep -E "ROS_|RMW|FASTRTPS|ROS2_" > env.txt
ros2 launch nav2_bringup tb3_simulation_launch.py headless:=True use_rviz:=False $LAUNCH > launch.log 2>&1 &
sleep 1
timeout -k 3 ${LIMIT:-60} python3 /compat/nav/navigate.py ${@:3} 2>navigate.log | grep RESULT
