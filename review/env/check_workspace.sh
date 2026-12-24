#!/usr/bin/env bash
# 在容器內執行。repo 以唯讀掛在 /src，先複製到容器內的 /ros2_ws 再建置，
# 所以 build 產物與 demo 私鑰都留在容器內，不會寫回 repo。
# 不用 set -e：每一步都要跑完並各自回報結果。
FAIL=0
step() { echo; echo "===== $* ====="; }
check() { if [ "$1" -eq 0 ]; then echo "RESULT PASS: $2"; else echo "RESULT FAIL($1): $2"; FAIL=1; fi; }

mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws || exit 1
export ROS_SECURITY_ENABLE=false  # 工作區預設要求保護；這裡的測試自行決定
source /opt/ros/humble/setup.bash

step 'liboqs + liboqs-python'
python3 /src/review/env/check_oqs.py; check $? 'ML-DSA-44 sign/verify'

step 'colcon build'
colcon build --symlink-install; check $? 'colcon build'
source install/setup.bash
ros2 pkg list | grep ros2_pqc

step 'colcon test'
colcon test --event-handlers console_direct+ >/tmp/test.log 2>&1; check $? 'colcon test'
grep -E 'passed|failed|error|no tests ran' /tmp/test.log
colcon test-result --verbose; check $? 'colcon test-result'

step 'demo keys (container only)'
ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite; check $? 'key generation'

step 'plain.launch.py + app_sig.launch.py（不同 ROS_DOMAIN_ID，同時跑）'
ROS_DOMAIN_ID=41 timeout -s INT 14 ros2 launch ros2_pqc_bringup plain.launch.py >/tmp/plain.log 2>&1 &
P1=$!
export ROS_DOMAIN_ID=42
timeout -s INT 14 ros2 launch ros2_pqc_bringup app_sig.launch.py >/tmp/app.log 2>&1 &
P2=$!
sleep 4
ros2 node list; ros2 topic list
# 明確指定型別：不指定時若 discovery 尚未完成，ros2 topic echo 會直接退出
timeout 8 ros2 topic echo --once /pqc/verify_event ros2_pqc_interfaces/msg/VerificationEvent >/tmp/event.log 2>&1; cat /tmp/event.log
wait $P1 $P2
grep -m2 'verified\[' /tmp/plain.log; echo "plain echo count: $(grep -c 'verified\[' /tmp/plain.log)"
grep -q 'verified\[' /tmp/plain.log; check $? 'plain: raw_cmd_pub -> plain_cmd_echo'
grep -q '^ok: true' /tmp/event.log; check $? 'app_sig: verify_event ok=true'
grep -m2 'verified\[' /tmp/app.log; echo "app_sig echo count: $(grep -c 'verified\[' /tmp/app.log)"
grep -q 'verified\[' /tmp/app.log; check $? 'app_sig: signer -> verifier -> verified_cmd_echo'

step 'benchmark launch files（count=100, 20 Hz，依序跑以免互相干擾）'
# 100 筆 / 20 Hz 約需 5 秒；15 秒仍未結束就視為沒有自行結束（exit=124）。
export ROS_DOMAIN_ID=43
for m in ${BENCH_MODES-plain app_sig}; do
  timeout -s INT 15 ros2 launch ros2_pqc_bringup bench_$m.launch.py count:=100 rate_hz:=20.0 output_csv:=/tmp/$m.csv >/tmp/bench_$m.log 2>&1
  RC=$?
  python3 - "$m" "$RC" <<'PY'
import csv, sys
mode, rc = sys.argv[1:]
rows = list(csv.DictReader(open(f'/tmp/{mode}.csv')))
seqs = {int(r['sequence']) for r in rows}
e2e = sorted(int(r['e2e_ns']) / 1e6 for r in rows)
ended = 'exited by itself' if rc == '0' else f'DID NOT EXIT BY ITSELF (exit={rc})'
print(f'{mode}: {ended}; rows={len(rows)}/100; missing sequence={sorted(set(range(100)) - seqs)}')
print(f'  e2e ms p50={e2e[len(e2e)//2]:.3f} p95={e2e[int(len(e2e)*.95)]:.3f} max={e2e[-1]:.3f}; '
      f'result_codes={sorted({r["result_code"] for r in rows})}')
print('  first rows:', [(r['sequence'], round(int(r['e2e_ns']) / 1e6, 3)) for r in rows[:3]])
PY
  check $? "bench_$m produced readable CSV"
done

echo; [ $FAIL -eq 0 ] && echo 'ALL CHECKS PASSED（benchmark 是否自行結束請看上方輸出，不列入判定）' || echo 'SOME CHECKS FAILED'
exit $FAIL
