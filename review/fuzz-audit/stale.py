"""若不確認結束就啟動下一輪：被 N-01 卡住的舊 verifier 與新的 verifier 同時存在時，會不會污染新一輪的事件？"""
import os, subprocess, sys, time
sys.path.insert(0, '/src/review/phase2-fuzz')
from collections import Counter
import rclpy, cdr, wire
from live import EXE, Live
rclpy.init()
os.environ |= {'LD_PRELOAD': '/tmp/shim.so', 'N01_SHUTDOWN_US': '50000'}
l = Live()                                   # 舊的一輪
l.proc.terminate(); time.sleep(3)
print('舊節點在 SIGTERM 3 秒後仍在：', l.proc.poll() is None, end='；')
del os.environ['LD_PRELOAD']
new = subprocess.Popen([EXE, '--ros-args', '-p', f'trust_store_path:={l.keys.store}'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
end = time.time() + 15
while time.time() < end and l.count_publishers('/pqc/verify_event') < 2: rclpy.spin_once(l, timeout_sec=.05)
for _ in range(40): rclpy.spin_once(l, timeout_sec=.05)
l.events.clear()
for i in range(20):
    l.pub.publish(cdr.encode(vars(wire.base(l.keys, time.time_ns(), seq=5000 + i))))
    t = time.time() + .1
    while time.time() < t: rclpy.spin_once(l, timeout_sec=.02)
c = Counter(e.sequence for e in l.events)
print('20 筆命令的事件數分布：', dict(Counter(c[5000 + i] for i in range(20))), '；重複的是第', [i + 1 for i in range(20) if c[5000 + i] > 1], '筆；舊節點已結束：', l.proc.poll() is not None)
new.kill(); new.wait(); l.proc.kill()
