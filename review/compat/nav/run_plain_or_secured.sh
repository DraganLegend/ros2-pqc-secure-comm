source /compat/nav/env.sh $1; mkdir -p /out/nav-$1; cd /out/nav-$1
env | grep -E "ROS_|RMW|FASTRTPS|GAZEBO_(MODEL|PLUG)" > env.txt
ros2 launch nav2_bringup tb3_simulation_launch.py headless:=True use_rviz:=False > launch.log 2>&1 &
sleep 1
timeout -k 3 150 python3 /compat/nav/navigate.py ${@:2} 2>navigate.log | grep RESULT
