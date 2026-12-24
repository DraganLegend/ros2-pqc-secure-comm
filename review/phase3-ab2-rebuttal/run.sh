#!/usr/bin/env bash
# 主機端執行。用法：run.sh <phase3-latency 目錄> <輸出目錄> [cold 次數] [mix 次數] [log 次數]；次數為 0 就略過該項。期間不要跑其他工作。A=8a226d5、C=c965a7e、B=1ded93d。
set -euo pipefail
P3=$(realpath "$1"); mkdir -p "$2"; O=$(realpath "$2"); H="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; R="$(git -C "$H" rev-parse --show-toplevel)"; N="p3-ab2-rebut-$$"
for x in A:8a226d5 C:c965a7e B:1ded93d; do git -C "$R" archive -o "$O/${x%:*}.tar" "${x#*:}" src; done
docker network create "$N" >/dev/null; trap 'docker network rm "$N" >/dev/null' EXIT
docker run --rm --init --name "$N" --network "$N" --shm-size 2g -e MIX="${MIX:-10000}" -v "$P3:/p3src:ro" -v "$H:/rebut:ro" -v "$O:/out" ros2-pqc-review:humble bash -c '
set -e; source /opt/ros/humble/setup.bash; mkdir /p3; cp /p3src/*.py /p3src/*.xml /p3/; export PYTHONDONTWRITEBYTECODE=1
for v in A C B; do mkdir /orig_$v; tar xf /out/$v.tar -C /orig_$v; done
for v in A C B B_nowait B_nolog B_mix; do mkdir /ws_$v; tar xf /out/${v:0:1}.tar -C /ws_$v; python3 /rebut/patch.py /ws_$v $v
  (cd /ws_$v && colcon build --symlink-install >/out/build_$v.txt 2>&1); done
{ for v in A C B B_nowait B_nolog B_mix; do echo "== $v"; diff -r /orig_${v:0:1}/src /ws_$v/src || true; done; echo "== B1 對 B 的 callback"; diff /orig_B/src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py /ws_B_mix/alt/B1.py || true; } >/out/variants.diff
cp -r /ws_A/src/keys /keys; (source /ws_A/install/setup.bash && ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /keys --overwrite) >/dev/null
{ uname -srm; nproc; grep -m1 "model name" /proc/cpuinfo; grep MemTotal /proc/meminfo; cat /proc/loadavg; } >/out/environment.txt
python3 /rebut/matrix.py /out/mix mix '"${4:-4}"'; python3 /rebut/matrix.py /out/cold cold '"${3:-150}"'; python3 /rebut/matrix.py /out/log log '"${5:-200}"'' 2>&1 | tee "$O/matrix.log"
