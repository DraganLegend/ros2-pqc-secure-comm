#!/usr/bin/env bash
# 主機端執行。用法：run.sh <對方分支解開後的目錄（含 src 與 review/phase3-latency）> <輸出目錄>。aa 約 50 分鐘、cold 約 12 分鐘，期間不要跑其他工作。
set -euo pipefail
P3=$(realpath "$1"); mkdir -p "$2"; O=$(realpath "$2"); H="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; N="p3-rebut-$$"
docker network create "$N" >/dev/null; trap 'docker network rm "$N" >/dev/null' EXIT
docker run --rm --init --name "$N" --network "$N" --cap-add SYS_NICE --shm-size 2g -v "$P3:/src:ro" -v "$H:/rebut:ro" -v "$O:/out" ros2-pqc-review:humble bash -c '
source /opt/ros/humble/setup.bash
for v in A B C; do mkdir -p /ws_$v && cp -r /src/src /ws_$v/
  if [ $v = C ]; then sed -i "s/^    def _on_raw_twist(self, msg: Twist) -> None:/&\n        end = time.perf_counter_ns() + 300_000\n        while time.perf_counter_ns() < end:\n            pass/" /ws_C/src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py; diff /ws_A/src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py /ws_C/src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py; fi
  (cd /ws_$v && colcon build --symlink-install >/out/build_$v.txt 2>&1); cp -r /ws_$v/src/keys /keys_$v
  (source /ws_$v/install/setup.bash && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /keys_$v --overwrite) >/dev/null
done
{ uname -srm; nproc; grep -m1 "model name" /proc/cpuinfo; grep MemTotal /proc/meminfo; } >/out/environment.txt
export PYTHONDONTWRITEBYTECODE=1
python3 /rebut/aa_matrix.py /out/aa aa && python3 /rebut/aa_matrix.py /out/cold cold' 2>&1 | tee "$O/matrix.log"
