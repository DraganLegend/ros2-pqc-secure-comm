# Nodes started from this workspace use DDS Security, or do not start. "pqc_fleet secure" and "pqc_fleet join" set it up.
# To opt out for one shell, set ROS_SECURITY_ENABLE=false before sourcing.
if [ -z "${ROS_SECURITY_ENABLE+x}" ]; then
  _ros2_pqc_env="${ROS2_PQC_DIR:-/etc/ros2_pqc}/current/env"
  if [ -r "$_ros2_pqc_env" ]; then
    . "$_ros2_pqc_env"
  else
    # Not set up yet: this keystore does not exist, so ROS refuses to start a node.
    export ROS_SECURITY_ENABLE=true ROS_SECURITY_STRATEGY=Enforce ROS_SECURITY_KEYSTORE="${ROS2_PQC_DIR:-/etc/ros2_pqc}/current/keystore"
  fi
  unset _ros2_pqc_env
fi
