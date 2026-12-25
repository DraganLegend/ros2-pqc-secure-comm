pkill -INT -f 'ros2 launch'; for i in 1 2 3 4 5 6 7 8; do sleep 1; pgrep -f 'gzserver|component_container|ros2 launch|robot_state' >/dev/null || break; done
pkill -KILL -f 'gzserver|component_container|robot_state_pub|rviz2|ros2_daemon|ros2-daemon'; ls /dev/shm | wc -l
