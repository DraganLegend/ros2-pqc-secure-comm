"""量測 SIGTERM 後節點是否結束。用法：sigterm_probe.py {verifier|plain} {idle|traffic} 次數
plain 是不含產品程式碼的最小 rclpy 節點，作為對照。逾 10 秒未結束時先送一筆訊息，仍未結束才送 SIGABRT，由 faulthandler 印出 Python 堆疊。"""
import os, signal, subprocess, sys, time
import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
import live as L

which, load, count = sys.argv[1], sys.argv[2], int(sys.argv[3])
PLAIN = '''
import rclpy
from rclpy.node import Node
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent
from geometry_msgs.msg import Twist
rclpy.init(); n = Node('plain')
e = n.create_publisher(VerificationEvent, '/pqc/verify_event', 100); v = n.create_publisher(Twist, '/cmd_vel/verified', 10)
s = n.create_subscription(SignedTwist, '/cmd_vel/signed', lambda m: (v.publish(m.command), e.publish(VerificationEvent())), 10)
try: rclpy.spin(n)
except KeyboardInterrupt: pass
finally:
    n.destroy_node()
    if rclpy.ok(): rclpy.shutdown()
'''
rclpy.init()
rig = Node('sigterm_probe')
from ros2_pqc_interfaces.msg import SignedTwist
pub = rig.create_publisher(SignedTwist, '/cmd_vel/signed', 10)
rig.create_subscription(Twist, '/cmd_vel/verified', lambda m: None, 10)
keys = L.Keys()
times, hangs, codes = [], 0, {}
for i in range(count):
    cmd = [L.EXE, '--ros-args', '-p', f'trust_store_path:={keys.store}'] if which == 'verifier' else [sys.executable, '-c', PLAIN]
    err = open(f'/tmp/out_probe_{os.getpid()}_{i}', 'wb+')
    p = subprocess.Popen(cmd, stdout=err, stderr=err, env={**os.environ, 'PYTHONFAULTHANDLER': '1'})
    end = time.monotonic() + 15
    while pub.get_subscription_count() < 1 and time.monotonic() < end:
        rclpy.spin_once(rig, timeout_sec=0.02)
    assert pub.get_subscription_count() == 1
    if load == 'traffic':
        for _ in range(30):
            pub.publish(SignedTwist()); rclpy.spin_once(rig, timeout_sec=0.002)
    t = time.monotonic(); p.send_signal(signal.SIGTERM)
    try:
        code = p.wait(10); times.append(time.monotonic() - t)
        codes[code] = codes.get(code, 0) + 1
    except subprocess.TimeoutExpired:
        hangs += 1
        state = [l.strip() for l in open(f'/proc/{p.pid}/status') if l.startswith(('State', 'Threads'))]
        # 先看下一筆訊息能否讓它醒來並結束，再取堆疊
        pub.publish(SignedTwist())
        try:
            print('HANG', i, '收到一筆訊息後結束，returncode', p.wait(5)); continue
        except subprocess.TimeoutExpired:
            pass
        p.send_signal(signal.SIGABRT); p.wait(5); err.seek(0)
        if hangs == 1:
            print('HANG', i, state, err.read().decode(errors='replace')[-2500:])
    while pub.get_subscription_count() and time.monotonic() < t + 40:
        rclpy.spin_once(rig, timeout_sec=0.02)
times.sort()
print(f'{which}/{load}: n={count} 未在 10 秒內結束={hangs} returncode={codes} 結束時間 p50={times[len(times)//2]:.3f}s max={times[-1]:.3f}s')
