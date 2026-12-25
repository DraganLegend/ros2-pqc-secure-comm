#!/usr/bin/env bash
# Runs src/ros2_pqc_tool/test/test_fleet.py against the installed .deb. Usage: test_fleet.sh humble|jazzy|lyrical FILE.deb [pytest arguments]
set -euo pipefail
DISTRO="$1"; DEB="$(realpath "$2")"; shift 2; REPO="$(cd "$(dirname "$0")/.." && pwd)"
declare -A IMAGES=([humble]=ros:humble-ros-base-jammy [jazzy]=ros:jazzy-ros-base-noble [lyrical]=ros:lyrical-ros-base)
docker run --rm --shm-size 1g -v "$DEB:/pqc.deb:ro" -v "$REPO/src/ros2_pqc_tool/test:/test:ro" "${IMAGES[$DISTRO]}" bash -c '
  dpkg -i /pqc.deb >/dev/null && export ROS_SECURITY_ENABLE=false && . "/opt/ros/$ROS_DISTRO/setup.bash" &&
  cd /tmp && python3 -m pytest -p no:cacheprovider -q -W ignore "$@" /test/test_fleet.py' - "$@"
