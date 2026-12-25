#!/usr/bin/env bash
# Installs the .deb on clean hosts (containers without a compiler) and goes through its life: installed but not set up,
# first host, second host, damage, upgrade, removal. pqc_fleet runs as root, nodes run as an ordinary user.
# Usage: test_install.sh FILE.deb [FILE.deb of the operator station, if it has another ROS 2 distribution]
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; P="fleet-$$"
declare -A DEB=([robot]="$(realpath "$1")" [outsider]="$(realpath "$1")" [station]="$(realpath "${2:-$1}")")
distro() { basename "${DEB[$1]}" | cut -d- -f2; }
finish() {
  echo "logs: $T"
  docker kill "$P-station" "$P-robot" "$P-outsider" >/dev/null
  docker rm "$P-station" "$P-robot" "$P-outsider" >/dev/null; docker network rm "$P" >/dev/null
  exit $FAILED
}
declare -A IMAGES=([humble]=ros:humble-ros-core-jammy [jazzy]=ros:jazzy-ros-core-noble [lyrical]=ros:lyrical-ros-core)
FAILED=0
result() { if [ "$2" = 0 ]; then echo "PASS  $1"; else echo "FAIL  $1"; FAILED=1; fi; }
no() { ! "$@"; }
# Clean host: ros-core as published, plus the package lists and the downloaded (not installed) libyaml-cpp of Ubuntu,
# so that "apt install" works on hosts without internet access.
ARCH="$(dpkg-deb -f "$1" Architecture)"
docker network create "$P" >/dev/null
for h in station robot outsider; do
  IMAGE="pqc-clean:$(distro $h)-$ARCH"
  docker build -q --platform "linux/$ARCH" --network host -t "$IMAGE" - >/dev/null <<D || exit 1
FROM ${IMAGES[$(distro $h)]}
RUN useradd -m ros && apt-get update -q && apt-get install -yqd \$(apt-cache depends libyaml-cpp-dev | sed -n 's/.*Depends: \(libyaml-cpp0.*\)/\1/p')
D
  docker run -d --platform "linux/$ARCH" --name "$P-$h" --hostname $h --network "$P" -e SUDO_USER=ros -v "${DEB[$h]}:/pqc.deb:ro" \
    -v "$HERE/test_node.py:/node.py:ro" "$IMAGE" sleep infinity >/dev/null || exit 1
done
address() { docker inspect -f "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}" "$P-$1"; }
timed() { local begin rc; begin=$(date +%s%N); "$@"; rc=$?; TIME="$((($(date +%s%N) - begin) / 1000000)) ms"; return $rc; }
root() { local h=$1; shift; docker exec "$P-$h" bash -c "$*" 2>&1; }                      # a shell without ROS
ros() { local h=$1; shift; docker exec -u ros "$P-$h" bash -c ". /opt/ros/\$ROS_DISTRO/setup.bash; $*" 2>&1; }  # a new shell with ROS
node() { local h=$1 s=$2 log=$3; shift 3; ros "$h" "timeout -s INT $s python3 /node.py $*" >"$T/$log" & }
T="$(mktemp -d)"; INSTALL='apt-get install -yq /pqc.deb'
scene() { # name: robot and station on their hosts, plus an outsider with other commands
  node robot 12 "$1.robot" robot; node station 11 "$1.station" station 0.25
  node outsider 11 "$1.outsider" station 9.0; (sleep 4; ros outsider 'timeout 9 python3 /node.py seen' >"$T/$1.seen") &
  wait $(jobs -p)
}
starts() { ros robot "timeout -s INT 4 python3 /node.py robot" >"$T/start"; grep -q '^up' "$T/start"; }
says() { ros robot true >"$T/said"; grep -q "$1" "$T/said"; }                             # what a new shell is told
works() { grep -q 'cmd 0.25' "$T/$1.robot" && grep -q 'chat hello 0.25' "$T/$1.robot" && grep -q 'answer from robot' "$T/$1.station"; }
environment() { ros robot 'env | grep -E "^(ROS|RMW|FAST)" | sort'; }

echo "== robot: $(basename "${DEB[robot]}"), $(stat -c %s "${DEB[robot]}") bytes; station: $(basename "${DEB[station]}")"
result 'the hosts have no compiler and no liboqs' "$(root robot 'command -v gcc g++ clang; ldconfig -p | grep liboqs; pip list 2>/dev/null | grep -i oqs' | grep -c .)"
environment >"$T/env.before"; root robot 'find / -xdev -not -path "/proc/*" -not -path "/sys/*" 2>/dev/null | sort' >"$T/files.before"

echo '-- installed, not set up'
timed root robot "$INSTALL" >"$T/install"; result "apt installs the file on a host without a compiler" $?; echo "      ($TIME)"
root station "$INSTALL" >/dev/null || { tail -n 5 "$T/install"; finish; }
environment >"$T/env.after"
result "the only change to the environment is ROS2_PQC_NOTICE" "$(diff "$T/env.before" <(grep -v '^ROS2_PQC_NOTICE=' "$T/env.after" | grep -v '^ros2_pqc:' ) >"$T/env.diff"; echo $?)"
says 'NOT protected'; result 'a new shell says that the host is not protected' $?
scene open; works open; result 'nodes on two hosts talk as before' $?
grep -q '^cmd 9.0' "$T/open.robot"; result 'control: an outsider moves the unprotected robot' $?
root robot 'pqc_fleet check' >"$T/check.open"; [ $? = 1 ] && grep -q 'NOT PROTECTED  this host is not set up' "$T/check.open"; result '"pqc_fleet check" reports it' $?
root robot 'pqc_fleet require' >"$T/require"; no starts; result '"pqc_fleet require": nodes refuse to start until the host is set up' $?
root robot 'pqc_fleet leave --yes' >>"$T/require"; starts; result 'control: they start again after "leave"' $?

echo '-- set up two hosts (network classical)'
A=$(address station); B=$(address robot)
timed root station "pqc_fleet secure --name station --operator --network classical --address $A" >"$T/secure"; result 'secure' $?; echo "      ($TIME)"
docker exec -d "$P-station" bash -c 'pqc_fleet invite >/invite 2>&1'
for _ in $(seq 50); do CODE=$(root station 'grep -oE "([A-Z2-7]{4}-){3}[A-Z2-7]{4}" /invite' | head -1); [ -n "$CODE" ] && break; sleep 0.1; done
timed root robot "pqc_fleet join $A $CODE --name robot_1 --command /cmd_vel --network classical --address $B" >"$T/join"; result 'join' $?; echo "      ($TIME)"
scene closed
if [ "$(distro robot)" != "$(distro station)" ] && [[ " $(distro robot) $(distro station) " = *" humble "* ]]; then
  grep -q '^cmd 0.25' "$T/closed.robot"; result 'commands work between Humble and a later distribution' $?
  no grep -q '^chat' "$T/closed.robot" && grep -q 'only signed command topics' "$T/join"; result 'known limit: nothing else does, and "join" says so' $?
else
  works closed; result 'topic, command and service work in new shells, nodes unchanged' $?
fi
no grep -qE '^(cmd|chat hello) 9' "$T/closed.robot"; result 'the outsider reaches nothing' $?
grep -q '^seen' "$T/closed.seen" && no grep -q "'robot'" "$T/closed.seen"; result 'the outsider does not see the robot' $?
grep -q 'session with station established' "$T/closed.robot"; result 'commands use the signed channel' $?
ros robot 'pqc_fleet check' >"$T/check.closed"; result '"pqc_fleet check" finds nothing' $?

echo '-- a protected host does not return to plain text by itself'
root robot 'mv /etc/ros2_pqc/current /etc/ros2_pqc/lost'; no starts; result 'configuration lost: nodes refuse to start' $?; root robot 'mv /etc/ros2_pqc/lost /etc/ros2_pqc/current'
root robot 'mv /etc/ros2_pqc /lost'; no starts; result 'the whole directory lost: nodes refuse to start' $?
grep -q 'must be protected' "$T/start"; result 'and the shell says why' $?; root robot 'mv /lost /etc/ros2_pqc'
docker exec -e ROS_SECURITY_ENABLE=false "$P-robot" bash -c '. "/opt/ros/$ROS_DISTRO/setup.bash"' >"$T/off" 2>&1; grep -q 'PLAIN TEXT' "$T/off"; result 'ROS_SECURITY_ENABLE=false is announced' $?
root robot 'apt-get remove -yq $(dpkg-deb -f /pqc.deb Package)' >"$T/remove"; [ $? != 0 ] && grep -q 'pqc_fleet leave' "$T/remove"; result 'the package cannot be removed yet' $?
root robot "$INSTALL --reinstall" >"$T/upgrade"; ros robot 'echo $ROS_SECURITY_ENABLE' >"$T/on"; grep -q '^true$' "$T/on"; result 'installing over it keeps the protection' $?
starts; result 'control: nodes start again' $?

echo '-- leave and remove'
root robot 'pqc_fleet leave' >"$T/leave"; [ $? = 1 ] && root robot 'test -e /etc/ros2_pqc/current'; result '"leave" without --yes changes nothing' $?
root robot 'pqc_fleet leave --yes' >"$T/leave.yes"; result 'leave --yes' $?
says 'NOT protected'; result 'the shell says that the host is not protected' $?
root robot 'apt-get remove -yq $(dpkg-deb -f /pqc.deb Package)' >"$T/remove2"; result 'the package can be removed' $?
environment | diff "$T/env.before" - >/dev/null; result 'the environment is the same as before the installation' $?
root robot 'find / -xdev -not -path "/proc/*" -not -path "/sys/*" 2>/dev/null | sort' | comm -13 "$T/files.before" - | grep -vE '/__pycache__|^/var/lib/dpkg|^/(root|home/ros)/.ros|^/tmp|^/dev/shm' >"$T/left"
no grep -vE '^/etc/ros2_pqc\.left-|^/var/lib/ros2_pqc$|libyaml-cpp' "$T/left"; result 'only the renamed configuration is left (and libyaml-cpp, for "apt autoremove")' $?
root robot "mv /etc/ros2_pqc.left-* /etc/ros2_pqc; $INSTALL" >/dev/null; ros robot 'echo $ROS_SECURITY_ENABLE' >"$T/on"; grep -q '^true$' "$T/on"; result 'and brings the protection back when renamed again' $?
finish
