#!/bin/sh
# pqc_fleet without loading ROS 2 first, also under sudo. A shell that has loaded ROS 2 keeps its settings.
if [ -z "${AMENT_PREFIX_PATH-}" ]; then
  export ROS2_PQC_NOTICE=shown  # pqc_fleet says it itself
  . @PREFIX@/setup.sh
fi
exec @PREFIX@/lib/ros2_pqc_tool/pqc_fleet "$@"
