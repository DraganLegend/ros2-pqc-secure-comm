#!/usr/bin/env python3
"""真正的 app_sig.launch.py：以 SIGKILL／SIGTERM 結束 signer，檢查自動重啟後的序號、舊命令與停機時間。
用法：respawn.py <keys_dir> <次數>"""
import os
import signal
import subprocess
import sys
import threading
import time

import rclpy
from geometry_msgs.msg import Twist
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent


def pids(name):
    r = subprocess.run(['pgrep', '-f', f'lib/ros2_pqc_{name}/{name}_node'], capture_output=True, text=True)
    return [int(x) for x in r.stdout.split()]


KEYS, N = sys.argv[1], int(sys.argv[2])
rclpy.init()
n = rclpy.create_node('probe')
pub = n.create_publisher(Twist, '/cmd_vel/raw', 10)
ev, out, sig = [], [], []
n.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: ev.append((time.monotonic(), m.result_code)), 100)
n.create_subscription(Twist, '/cmd_vel/verified', lambda m: m.linear.x > 1 and out.append(
    (time.monotonic(), m.linear.x)), 100)                   # 略過 launch 內建示範發佈者的固定值 0.2
n.create_subscription(SignedTwist, '/cmd_vel/signed', lambda m: sig.append(m.sequence), 100)


def send():                                                # 以送出時刻當作命令內容，收到時即可算出延遲
    m = Twist()
    m.linear.x = time.monotonic()
    pub.publish(m)


n.create_timer(.02, send)
threading.Thread(target=rclpy.spin, args=(n,), daemon=True).start()
L = subprocess.Popen(['ros2', 'launch', 'ros2_pqc_bringup', 'app_sig.launch.py', f'keys_dir:={KEYS}'],
                     stdout=open('/tmp/launch.log', 'w'), stderr=subprocess.STDOUT)
while not out:
    time.sleep(.1)
time.sleep(1)
gaps, first = [], []
for i in range(N):
    p = pids('signer')
    assert len(p) == 1, p
    os.kill(p[0], signal.SIGKILL if i % 2 else signal.SIGTERM)
    t = time.monotonic()
    time.sleep(.3)
    k = len(out)
    last = out[-1][0]
    while len(out) == k and time.monotonic() - t < 15:
        time.sleep(.01)
    gaps.append(round(out[k][0] - last, 2) if len(out) > k else None)
    first.append(round((out[k][0] - out[k][1]) * 1000) if len(out) > k else None)
    time.sleep(.7)
codes = [c for _, c in ev]
print('停機秒數', gaps)
print('重啟後第一筆命令從送出到執行（ms）', first)
print('最大命令延遲（ms）', round(max(a - b for a, b in out) * 1000), '；結果碼', {c: codes.count(c) for c in set(codes)},
      '；sequence 嚴格遞增', all(a < b for a, b in zip(sig, sig[1:])), '；signer 行程數', len(pids('signer')))
if N % 2:                                                  # 奇數次：在等待重啟的 1 秒內停止 launch
    os.kill(pids('signer')[0], signal.SIGKILL)
    time.sleep(.5)
L.send_signal(signal.SIGINT)
try:
    print('launch 結束碼', L.wait(15))
except subprocess.TimeoutExpired:
    print('launch 未結束')
time.sleep(1.5)
print('結束後殘留 signer／verifier', pids('signer'), pids('verifier'), flush=True)
os._exit(0)
