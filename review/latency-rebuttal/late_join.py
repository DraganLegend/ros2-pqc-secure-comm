"""未修改的 signer_node 先啟動並持續處理 20 Hz 命令（已配對、已暖機），再反覆啟動全新的 verifier_node。
用法：late_join.py <次數> <輸出 csv>。若長尾只屬於 signer 或 runner 冷啟動，這裡不應出現。"""
import csv, subprocess, sys, time
import rclpy
from geometry_msgs.msg import Twist
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import VerificationEvent
N, OUT = int(sys.argv[1]), sys.argv[2]; I = '/ros2_ws/install'; K = '/ros2_ws/src/keys'
rclpy.init(); n = rclpy.create_node('late_join'); q = QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE)
pub = n.create_publisher(Twist, '/cmd_vel/raw', q); ev = []
n.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: ev.append((time.perf_counter_ns() / 1e6, m.sequence, m.age_ns / 1e6, m.result_code)), q)
k = [0]
def tick():
    m = Twist(); m.linear.x = float(k[0]); k[0] += 1; pub.publish(m)
n.create_timer(.05, tick)
def spin(s):
    e = time.monotonic() + s
    while time.monotonic() < e: rclpy.spin_once(n, timeout_sec=.01)
run = lambda p, x, *a: subprocess.Popen([f'{I}/{p}/lib/{p}/{x}', '--ros-args', '-p', *a], stderr=subprocess.DEVNULL)
s = run('ros2_pqc_signer', 'signer_node', f'private_key_path:={K}/signer/mldsa44_private.key'); spin(3)
w = csv.writer(open(OUT, 'w')); w.writerow('rep t seq age_ms code'.split()); tails = 0
for r in range(N):
    ev.clear(); v = run('ros2_pqc_verifier', 'verifier_node', f'trust_store_path:={K}/trust/trust_store.yaml'); spin(1.9 + r % 7 * .007)
    v.terminate(); v.wait(); w.writerows([r, *e] for e in ev); a = [e[2] for e in ev]; tails += bool(a) and max(a) > 10
    print(r, 'n', len(ev), '前五筆 age', [round(x, 1) for x in a[:5]], '第六筆後最大', round(max(a[5:], default=0), 2), flush=True); spin(.3)
s.terminate(); s.wait(); print(f'出現 >10 ms 的 verifier 啟動: {tails}/{N}')
