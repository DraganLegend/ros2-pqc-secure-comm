#!/usr/bin/env python3
"""R-06 根因分離：預設用與產品無關的最小 rclpy echo 節點。
用法：shm_matrix.py <echo|verifier> <INT|KILL> <次數> [重啟前等待秒] [survivor|fresh] [逾時秒]
survivor：探測程序全程存活；fresh：每次重啟後改用全新的探測程序。
環境變數 DEPTH：探測端 publisher 的 KEEP_LAST 深度，預設 10（與產品 signer 相同；原報告的 harness 用 1000）。"""
import os
import signal
import subprocess
import sys
import time

import rclpy
from std_msgs.msg import Int64

ME = os.path.abspath(__file__)
DEPTH = int(os.environ.get('DEPTH', 10))


def echo():
    rclpy.init()
    n = rclpy.create_node('echo')
    p = n.create_publisher(Int64, '/pong', 10)
    n.create_subscription(Int64, '/ping', p.publish, 10)
    try:
        rclpy.spin(n)
    except KeyboardInterrupt:
        pass


class Prober:
    def __init__(self, target):
        rclpy.init()
        self.n = rclpy.create_node('prober')
        self.got = set()
        if target == 'echo':
            self.p = self.n.create_publisher(Int64, '/ping', DEPTH)
            self.n.create_subscription(Int64, '/pong', lambda m: self.got.add(m.data), 10)
        else:
            from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent
            self.T = SignedTwist
            self.p = self.n.create_publisher(SignedTwist, '/cmd_vel/signed', DEPTH)
            self.n.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: self.got.add(m.sequence), 10)
        self.target, self.i = target, 0

    def wait(self, timeout):
        t, first = time.time(), self.i + 1
        while time.time() - t < timeout:
            self.i += 1
            if self.target == 'echo':
                self.p.publish(Int64(data=self.i))
            else:
                self.p.publish(self.T(sequence=self.i, payload_version=99))
            end = time.time() + .05
            while time.time() < end:
                rclpy.spin_once(self.n, timeout_sec=.01)
            if any(g >= first for g in self.got):
                return round(time.time() - t, 2)
        return None


def main():
    target, sig, n = sys.argv[1], getattr(signal, 'SIG' + sys.argv[2]), int(sys.argv[3])
    wait, mode = float((sys.argv[4:5] or [0])[0]), (sys.argv[5:6] or ['survivor'])[0]
    limit = float((sys.argv[6:7] or [8])[0])
    cmd = [sys.executable, ME, '_echo'] if target == 'echo' else \
        ['/ros2_ws/install/ros2_pqc_verifier/lib/ros2_pqc_verifier/verifier_node', '--ros-args', '-p',
         'trust_store_path:=/tmp/keys/trust/trust_store.yaml']

    def spawn():
        return subprocess.Popen(cmd, stderr=subprocess.DEVNULL)

    def fresh(env=None):
        r = subprocess.run([sys.executable, ME, '_probe', target, str(limit)], capture_output=True, text=True,
                           env={**os.environ, **(env or {})})
        return r.stdout.strip()
    child = spawn()
    pr = Prober(target) if mode == 'survivor' else None
    first = pr.wait(15) if pr else fresh()
    out, dead = [], None
    for _ in range(n):
        child.send_signal(sig)
        child.wait(10)
        time.sleep(wait)
        child = spawn()
        r = pr.wait(limit) if pr else fresh()
        out.append(r)
        if r in (None, 'None') and dead is None:
            dead = {'新探測程序(預設)': fresh(), '新探測程序(只用 UDP)':
                    fresh({'FASTRTPS_DEFAULT_PROFILES_FILE': os.path.join(os.path.dirname(ME), 'udp.xml')})}
            if len(out) >= 4:
                break
    bad = sum(x in (None, 'None') for x in out)
    print(f'{" ".join(sys.argv[1:])} DEPTH={DEPTH} transport={"UDP" if "FASTRTPS_DEFAULT_PROFILES_FILE" in os.environ else "default"}'
          f' 首次={first} 重啟後秒數={out} 逾時={bad}/{len(out)} shm檔={len(os.listdir("/dev/shm"))}'
          + (f' 首次卡住時 {dead}' if dead else ''), flush=True)
    child.send_signal(signal.SIGINT)
    os._exit(0)


if sys.argv[1] == '_echo':
    echo()
elif sys.argv[1] == '_probe':
    print(Prober(sys.argv[2]).wait(float(sys.argv[3])))
    sys.stdout.flush()
    os._exit(0)
else:
    main()
