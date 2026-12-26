#!/bin/bash
# One command puts the gate on a robot with Ubuntu 24.04 and ROS 2 Jazzy:
#   sudo ./install.sh [--cmd-vel /cmd_vel] [--odom /odom] [--stamped] [--max-linear 0.3] [--max-angular 0.8] [--robot-user NAME] ...
# All options except --robot-user and --wheel go to "ai-gate init"; see "ai-gate init --help".
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
wheel_name=mcm_agent_interlock-1.1.0-py3-none-any.whl
wheel_sha=3520f105409461d9783b7d734a542e60be176ddcff17755b075a1b5163efe040
robot_user=${SUDO_USER:-} wheel='' init=() setups=(/opt/ros/jazzy/setup.bash)

while [ $# -gt 0 ]; do
  case $1 in
    --robot-user) robot_user=$2; shift 2;;
    --wheel) wheel=$2; shift 2;;
    --setup) setups+=("$2"); init+=("$1" "$2"); shift 2;;
    *) init+=("$1"); shift;;
  esac
done
[ "$(id -u)" = 0 ] || { echo 'install.sh: run it with sudo' >&2; exit 1; }
[ -d /run/systemd/system ] || { echo 'install.sh: this needs systemd' >&2; exit 1; }
[ -r /opt/ros/jazzy/setup.bash ] || { echo 'install.sh: ROS 2 Jazzy is not in /opt/ros/jazzy' >&2; exit 1; }
umask 022

need=()
[ -d /opt/ros/jazzy/share/sros2 ] || need+=(ros-jazzy-sros2)
# shellcheck disable=SC2016
bash -c 'for s in "$@"; do . "$s"; done; ros2 pkg prefix rosbridge_server' x "${setups[@]}" >/dev/null 2>&1 || need+=(ros-jazzy-rosbridge-server)
if [ ${#need[@]} -gt 0 ]; then
  apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${need[@]}"
fi

tmp=$(mktemp)
if [ -n "$wheel" ]; then cp "$wheel" "$tmp"; else
  python3 - "$wheel_name" "$tmp" <<'PY'
import json, sys, urllib.request
files = json.load(urllib.request.urlopen('https://pypi.org/pypi/mcm-agent-interlock/1.1.0/json', timeout=60))['urls']
url = next(f['url'] for f in files if f['filename'] == sys.argv[1])
open(sys.argv[2], 'wb').write(urllib.request.urlopen(url, timeout=60).read())
PY
fi
echo "$wheel_sha  $tmp" | sha256sum -c --quiet || { echo 'install.sh: the interlock package is not the expected one' >&2; exit 1; }

install -d /etc/ai-gate /opt/ai-gate /opt/ai-gate/lib
python3 -I -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall("/opt/ai-gate/lib")' "$tmp"
rm -f "$tmp"
install -m 755 "$here/ai_gate.py" "$here/ros_run" /opt/ai-gate/
install -m 644 "$here/ros_side.py" "$here/limiter.py" "$here/udp_only.xml" /opt/ai-gate/
chmod -R go-w /opt/ai-gate  # where /opt has default ACLs, umask has no effect
ln -sfn /opt/ai-gate/ai_gate.py /usr/local/bin/ai-gate

ai-gate init "${init[@]}"
ai-gate apply
if [ -n "$robot_user" ] && [ "$robot_user" != root ]; then
  usermod -aG aigate-robot "$robot_user"
  echo "$robot_user may now start the nodes of the robot. Log in again first."
fi
cat <<'T'

Installed. The robot is not open for an AI yet. Three steps are left:
  1. Start the nodes of the robot in a shell with:   . /etc/ai-gate/robot.bash
     The driver of the base also needs a remap, or nothing moves it:   --ros-args -r /cmd_vel:=/base/cmd_vel
     (or the names in /etc/ai-gate/gate.toml). The teleop device belongs on /cmd_vel_teleop.
  2. Measure that the base stops without commands:   sudo ai-gate base-test
  3. Check everything and open the entrance:         sudo ai-gate start
Run the AI only with "sudo ai-gate run -- COMMAND" or on another computer. Under your own account it would have your rights.
T
