#!/usr/bin/env bash
# fsync 很慢（LD_PRELOAD 讓每次 fsync 等 SLOW 秒）時：驗證延遲、存檔落後多少、SIGTERM 能否結束。用法：state_fsync.sh <keys_dir>
K=$1; L=/ros2_ws/install; export ROS_LOG_DIR=/tmp/lg
cat > /tmp/s.c <<'C'
#include <stdlib.h>
#include <unistd.h>
#include <sys/syscall.h>
int fsync(int fd){ sleep(atoi(getenv("SLOW"))); return syscall(SYS_fsync, fd); }
C
gcc -shared -fPIC -o /tmp/s.so /tmp/s.c
cat > /tmp/drive.py <<'P'
import sys, time, threading, rclpy
from geometry_msgs.msg import Twist
from ros2_pqc_interfaces.msg import VerificationEvent
rclpy.init(); n = rclpy.create_node('d'); ev = []; p = n.create_publisher(Twist, '/cmd_vel/raw', 10); sent = {}
n.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: ev.append((m.result_code, m.age_ns / 1e6)), 100)
n.create_timer(.01, lambda: p.publish(Twist()))
threading.Thread(target=rclpy.spin, args=(n,), daemon=True).start()
time.sleep(9); a = sorted(x[1] for x in ev)
print(f'  事件 {len(ev)}，非 OK {sum(x[0] != 0 for x in ev)}，簽章到收到 p50 {a[len(a)//2]:.2f} ms，p99 {a[len(a)*99//100]:.2f} ms，最大 {a[-1]:.1f} ms', flush=True)
import os; os._exit(0)
P
$L/ros2_pqc_signer/lib/ros2_pqc_signer/signer_node --ros-args -p private_key_path:=$K/signer/mldsa44_private.key >/dev/null 2>&1 &
for s in 0 4 100; do
  export HOME=$(mktemp -d) SLOW=$s; F=$HOME/.ros/ros2_pqc/clock_state.0.cmd_vel.verified
  LD_PRELOAD=/tmp/s.so $L/ros2_pqc_verifier/lib/ros2_pqc_verifier/verifier_node --ros-args -p trust_store_path:=$K/trust/trust_store.yaml >/tmp/v.log 2>&1 &
  P=$!; sleep 2; echo "fsync 等待 $s s"; python3 /tmp/drive.py 2>/dev/null
  echo "  此刻檔案比時鐘落後 $(python3 -c "import time,sys;print(round(time.time()-int(open('$F').read())/1e9,1))" 2>/dev/null || echo '（從未存成）') s"
  t=$(date +%s%N); kill -TERM $P; wait $P; echo "  SIGTERM 結束碼 $?，$(( ($(date +%s%N)-t)/1000000 )) ms"; grep -E 'WARN|ERROR|Traceback|Fatal' /tmp/v.log | grep -v liboqs | cut -d: -f2- | sort | uniq -c
done
echo "存檔一直失敗時的 SIGTERM（20 次）"
H=$(mktemp -d); echo x > $H/.ros
for i in $(seq 20); do HOME=$H $L/ros2_pqc_verifier/lib/ros2_pqc_verifier/verifier_node --ros-args -p trust_store_path:=$K/trust/trust_store.yaml >/tmp/v.log 2>&1 & P=$!; sleep 1.7; kill -TERM $P; wait $P; echo "  結束碼 $? 錯誤行 $(grep -c Traceback /tmp/v.log)"; done | sort | uniq -c
kill %1
