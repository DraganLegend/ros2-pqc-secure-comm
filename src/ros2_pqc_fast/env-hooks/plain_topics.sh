# Topics without protection stay on this host. The setup files of ROS have already set ROS_LOCALHOST_ONLY=0 at this
# point if nobody chose a value, which looks the same as a 0 that the user set. So a 0 does not count as a choice here.
# To let plain topics onto the network, set ROS2_PQC_LOCAL_TOPICS=0 before sourcing, or ROS_LOCALHOST_ONLY=0 afterwards.
# Nothing changes if DDS Security (SROS2) is enforced, because the topics are encrypted then.
if [ "${ROS2_PQC_LOCAL_TOPICS-}" != 0 ] &&
  ! { [ "${ROS_SECURITY_ENABLE-}" = true ] && [ "${ROS_SECURITY_STRATEGY-}" = Enforce ]; }; then
  export ROS_LOCALHOST_ONLY=1
fi
