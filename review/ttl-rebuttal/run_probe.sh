#!/usr/bin/env bash
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
docker run --rm --network none -v "$HERE:/p:ro" ros2-pqc-ttl:humble bash -c "
  source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash
  ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /tmp/keys --overwrite >/dev/null 2>&1
  timeout -k 5 90 python3 /p/ttl02_probe.py /tmp/keys" 2>&1 | grep -vE 'UserWarning|warnings.warn|oqs-python|from oqs.oqs import'
