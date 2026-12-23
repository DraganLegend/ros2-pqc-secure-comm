#!/usr/bin/env bash
# 用法：one.sh <default|udp> <rebut|shm> <參數...>。每次一個獨立容器；DOCKER_ARGS 可改 IPC 等條件。
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; T=$1 K=$2; shift 2
E=(); [ "$T" = udp ] && E=(-e FASTRTPS_DEFAULT_PROFILES_FILE=/t/udp.xml)
S=/t/rebut.py; [ "$K" = shm ] && S=/t/shm_matrix.py
# shellcheck disable=SC2086
docker run --rm --init ${DOCKER_ARGS:---network none --shm-size 512m} "${E[@]}" -e PYTHONWARNINGS=ignore -e PYTHONDONTWRITEBYTECODE=1 -v "$HERE:/t:ro" ros2-pqc-ttl:humble bash -c '
  source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash
  ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /tmp/keys --overwrite >/dev/null 2>&1
  timeout -k 5 170 python3 "$@"; echo "exit=$?"' _ "$S" "$@" 2>&1
