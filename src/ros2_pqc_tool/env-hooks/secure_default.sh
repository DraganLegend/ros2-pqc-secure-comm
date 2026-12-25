# What a shell gets that loads ROS 2:
#   host set up with pqc_fleet      DDS Security. If its files are missing or unreadable, nodes refuse to start.
#   "pqc_fleet require" was used    nodes refuse to start until the host is set up.
#   neither                         nothing changes, and a notice says that nodes are not protected.
# A host that was set up never returns to plain text by itself; only "pqc_fleet leave" does that.
# ROS_SECURITY_ENABLE=false before loading ROS 2 switches the protection off for one shell.
_ros2_pqc_dir="${ROS2_PQC_DIR:-/etc/ros2_pqc}"
if [ -r "$_ros2_pqc_dir/current/env" ]; then
  _ros2_pqc_state=protected
elif [ -n "${ROS2_PQC_DIR-}" ] || [ -e /var/lib/ros2_pqc/protected ] || [ -d "$_ros2_pqc_dir/versions" ] ||
  [ -L "$_ros2_pqc_dir/current" ] || { [ -d "$_ros2_pqc_dir" ] && [ ! -x "$_ros2_pqc_dir" ]; }; then
  _ros2_pqc_state=broken
else
  _ros2_pqc_state=never
fi
case "${ROS_SECURITY_ENABLE:-unset}/$_ros2_pqc_state" in
  unset/protected)
    . "$_ros2_pqc_dir/current/env"
    ;;
  unset/broken)
    echo "ros2_pqc: this host must be protected, but $_ros2_pqc_dir/current/env cannot be read. ROS 2 nodes will not start." >&2
    echo 'ros2_pqc: set it up with "pqc_fleet secure" or "pqc_fleet join", or give up the protection with "pqc_fleet leave".' >&2
    export ROS_SECURITY_ENABLE=true ROS_SECURITY_STRATEGY=Enforce ROS_SECURITY_KEYSTORE="$_ros2_pqc_dir/current/keystore"
    ;;
  unset/never)
    if [ -z "${ROS2_PQC_NOTICE-}" ]; then
      echo 'ros2_pqc: this host is NOT protected. ROS 2 nodes talk in plain text, as without ros2_pqc.' >&2
      echo 'ros2_pqc: protect it with "pqc_fleet secure" or "pqc_fleet join". ROS_SECURITY_ENABLE=false hides this notice.' >&2
    fi
    export ROS2_PQC_NOTICE=shown
    ;;
  true/* | */never) ;;
  *)
    echo "ros2_pqc: ROS_SECURITY_ENABLE=$ROS_SECURITY_ENABLE switches off the protection of this host. Nodes of this shell talk in PLAIN TEXT." >&2
    ;;
esac
unset _ros2_pqc_dir _ros2_pqc_state
