#!/usr/bin/env bash
# 主機端執行，約 10 分鐘。用法：startup.sh <run.sh 的輸出目錄（取用其中的 A.tar、C.tar、B.tar）> [次數]
set -euo pipefail
O=$(realpath "$1"); H="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
docker run --rm --init --network none --shm-size 1g -v "$H:/rebut:ro" -v "$O:/out" ros2-pqc-review:humble bash -c '
set -e; source /opt/ros/humble/setup.bash; export PYTHONDONTWRITEBYTECODE=1
for v in A C B B_nolog B_nolog_all; do mkdir /ws_$v; tar xf /out/${v:0:1}.tar -C /ws_$v; done; python3 /rebut/startup.py prepare
for v in A C B B_nolog B_nolog_all; do (cd /ws_$v && colcon build --symlink-install >/dev/null 2>&1); done
cp -r /ws_A/src/keys /keys; (source /ws_A/install/setup.bash && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /keys --overwrite) >/dev/null; ls -ld /keys /keys/signer /keys/trust /keys/*/*
python3 /rebut/startup.py run '"${2:-40}"' /out/startup.json'
