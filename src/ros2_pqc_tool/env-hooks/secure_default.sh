# Nodes started from this workspace use DDS Security, or do not start. "pqc_fleet secure" and "pqc_fleet join" set it up.
# To opt out for one shell, set ROS_SECURITY_ENABLE=false before sourcing.
if [ -z "${ROS_SECURITY_ENABLE+x}" ]; then
  _ros2_pqc_env="${ROS2_PQC_DIR:-/etc/ros2_pqc}/current/env"
  if [ -r "$_ros2_pqc_env" ]; then
    . "$_ros2_pqc_env"
  else
    # Not set up yet: this keystore does not exist, so ROS refuses to start a node.
    echo 'ros2_pqc: this host is not set up yet, so ROS nodes will not start. Run "pqc_fleet secure" or "pqc_fleet join", then source again.' >&2
    export ROS_SECURITY_ENABLE=true ROS_SECURITY_STRATEGY=Enforce ROS_SECURITY_KEYSTORE="${ROS2_PQC_DIR:-/etc/ros2_pqc}/current/keystore"
  fi
  unset _ros2_pqc_env
elif [ "$ROS_SECURITY_ENABLE" != true ]; then
  # The login shell of a protected host has loaded our settings for DDS. Without security they would send plain topics to
  # other hosts, because they override ROS_LOCALHOST_ONLY.
  case "${FASTRTPS_DEFAULT_PROFILES_FILE-}" in
    "$(readlink -f "${ROS2_PQC_DIR:-/etc/ros2_pqc}")"/current/*) unset FASTRTPS_DEFAULT_PROFILES_FILE ;;
  esac
  if [ "${RMW_IMPLEMENTATION-}" = rmw_pqc_cpp ]; then unset RMW_IMPLEMENTATION; fi
fi
