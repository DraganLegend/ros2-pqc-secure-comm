#!/bin/bash
# Checks assumptions of DESIGN.md sections 2.1 and 3 with real SROS2 (Enforce) and a stand-in for Nav2. Run it in a throw-away container:
#   docker run --rm --network none -v "$PWD:/w:ro" ros:jazzy-ros-base bash /w/check.sh
. /opt/ros/jazzy/setup.bash
cd "$(mktemp -d)" || exit 1
export ROS_DOMAIN_ID=7 RMW_IMPLEMENTATION=rmw_fastrtps_cpp PYTHONUNBUFFERED=1

policy() {  # role, rules
  echo "<policy version=\"0.2.0\"><enclaves><enclave path=\"/$1\"><profiles><profile ns=\"/\" node=\"$1\">$2</profile></profiles></enclave></enclaves></policy>" > "$1.xml"
  ros2 security create_enclave ks "/$1" > /dev/null && ros2 security create_permission ks "/$1" "$1.xml" > /dev/null
}
all='<topics publish="ALLOW" subscribe="ALLOW"><topic>*</topic></topics><services reply="ALLOW" request="ALLOW"><service>*</service></services><actions call="ALLOW" execute="ALLOW"><action>*</action></actions>'
own='<topics publish="ALLOW" subscribe="ALLOW"><topic>/parameter_events</topic></topics><topics publish="ALLOW"><topic>/rosout</topic></topics><services reply="ALLOW"><service>~/*</service></services>'
ros2 security create_keystore ks > /dev/null
policy open_robot "$all"                                                                    # as in the prototype
policy robot "<topics publish=\"DENY\"><topic>/base/cmd_vel</topic></topics>$all"           # one rule more
policy limiter "$own<topics publish=\"ALLOW\"><topic>/base/cmd_vel</topic></topics><topics subscribe=\"ALLOW\"><topic>/cmd_vel</topic></topics>"
policy core "$own<topics publish=\"ALLOW\"><topic>/agent/status</topic></topics><topics subscribe=\"ALLOW\"><topic>/agent/request</topic></topics><actions call=\"ALLOW\"><action>/navigate_to_pose</action></actions>"
policy front "$own<topics publish=\"ALLOW\"><topic>/agent/request</topic></topics><topics subscribe=\"ALLOW\"><topic>/agent/status</topic></topics>"
export ROS_SECURITY_ENABLE=true ROS_SECURITY_STRATEGY=Enforce ROS_SECURITY_KEYSTORE=$PWD/ks

exec 3>&1  # results. What the programs themselves write is full of DDS messages and goes to log.*
as() { ROS_SECURITY_ENCLAVE_OVERRIDE=/$1 python3 "$(dirname "$0")/roles.py" "$1" "${@:2}" >> "log.$1" 2>&1; }

echo '== 1. the base listens only to the limiter'
as robot base 35 & sleep 3
as robot say /base/cmd_vel 1; as robot say /cmd_vel 2; as limiter say /base/cmd_vel 3; as core say /base/cmd_vel 4; as core say /cmd_vel 5
wait
echo '-- control: the identity of the prototype, without the DENY rule'
as open_robot base 15 & sleep 3
as open_robot say /base/cmd_vel 1
wait

echo '== 2. goals: who may send, who sees them, and cancelling after a restart'
as robot navigation 55 & sleep 3
as front send 11
as robot send 22 & sleep 2                     # the person's goal
as core send 33 & sleep 4                      # the agent's goal; this process is killed
pkill -9 -f 'roles.py core send'; wait $! 2> /dev/null; sleep 1
as core look                                   # a new process, which only knows the number 33 from the disk
as core cancel 33
as core look
wait

echo '== 3. seconds until a new process of the limiter is connected to the base'
as robot base 65 & sleep 3
end=$((SECONDS + 55)); while [ $SECONDS -lt $end ]; do as limiter connect 0; done; echo
wait
