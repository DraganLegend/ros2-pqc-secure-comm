#!/usr/bin/env bash
# 主機端執行。用法：run.sh <phase3-latency 目錄（fde233f）> <輸出目錄> [cold 次數] [tick 段數] [stall 次數]。期間不要跑其他工作。
set -euo pipefail
P3=$(realpath "$1"); mkdir -p "$2"; O=$(realpath "$2"); H="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; R="$(git -C "$H" rev-parse --show-toplevel)"; N="p3-ab-rebut-$$"
git -C "$R" archive -o "$O/A.tar" 8a226d5 src; git -C "$R" archive -o "$O/B.tar" c965a7e src
docker network create "$N" >/dev/null; trap 'docker network rm "$N" >/dev/null' EXIT
docker run --rm --init --name "$N" --network "$N" --shm-size 2g -v "$P3:/p3src:ro" -v "$H:/rebut:ro" -v "$O:/out" ros2-pqc-review:humble bash -c '
set -e; source /opt/ros/humble/setup.bash; mkdir /p3; cp /p3src/*.py /p3src/*.xml /p3/; export PYTHONDONTWRITEBYTECODE=1
for v in A A_wait B B_nowait B_wait200 B_tick B_notick; do mkdir /ws_$v; tar xf /out/${v:0:1}.tar -C /ws_$v; python3 /rebut/patch.py /ws_$v $v
  (cd /ws_$v && colcon build --symlink-install >/out/build_$v.txt 2>&1); done
for v in A_wait:A B_nowait:B B_wait200:B B_tick:B B_notick:B; do echo "== $v"; diff -r /ws_${v#*:}/src /ws_${v%:*}/src || true; done >/out/variants.diff
cp -r /ws_A/src/keys /keys; (source /ws_A/install/setup.bash && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /keys --overwrite) >/dev/null
{ uname -srm; nproc; grep -m1 "model name" /proc/cpuinfo; grep MemTotal /proc/meminfo; cat /proc/loadavg; } >/out/environment.txt
python3 /rebut/matrix.py /out/stall stall '"${5:-3}"'; python3 /rebut/matrix.py /out/cold cold '"${3:-100}"'; python3 /rebut/matrix.py /out/tick tick '"${4:-15}"'' 2>&1 | tee "$O/matrix.log"
