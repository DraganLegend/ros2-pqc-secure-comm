"""未修改的 signer_node 與 verifier_node，不用原作者探針。測 LAT-02 / 07 / 09（比例與負載）及 LAT-06（raw 段延遲超過 TTL）。
e2e = 本程式 publish 到收到 /cmd_vel/verified，以 linear.x 配對。"""
import os, signal, subprocess, sys, time
import rclpy
from geometry_msgs.msg import Twist
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent
I, K = '/ros2_ws/install', '/ros2_ws/src/keys'; now = time.perf_counter_ns
q_ = lambda v, p: sorted(v)[int(p * (len(v) - 1))]
rclpy.init(); n = rclpy.create_node('chain'); q = QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE)
sent, ver, seq, ev = {}, {}, {}, {}
pub = n.create_publisher(Twist, '/cmd_vel/raw', q)
n.create_subscription(Twist, '/cmd_vel/verified', lambda m: ver.setdefault(int(m.linear.x), now()), q)
n.create_subscription(SignedTwist, '/cmd_vel/signed', lambda m: seq.setdefault(int(m.command.linear.x), int(m.sequence)), q)
n.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: ev.setdefault(int(m.sequence), m), q)
run = lambda p, x, a: subprocess.Popen([f'{I}/{p}/lib/{p}/{x}', '--ros-args', '-p', a], stderr=subprocess.DEVNULL)
s = run('ros2_pqc_signer', 'signer_node', f'private_key_path:={K}/signer/mldsa44_private.key'); v = run('ros2_pqc_verifier', 'verifier_node', f'trust_store_path:={K}/trust/trust_store.yaml')
def spin(sec):
    e = time.monotonic() + sec
    while time.monotonic() < e: rclpy.spin_once(n, timeout_sec=max(0, min(.02, e - time.monotonic())))
k = 0
def send():
    global k
    m = Twist(); m.linear.x = float(k); sent[k] = now(); pub.publish(m); k += 1; return k - 1
def block(label, cnt, burn):
    b = [subprocess.Popen([sys.executable, '-c', 'while True: pass']) for _ in range(burn)]; spin(.5); ids = []
    for _ in range(cnt): ids.append(send()); spin(.05)
    spin(.5); [(x.kill(), x.wait()) for x in b]
    P = [((ver[i] - sent[i]) / 1e6, ev[seq[i]].age_ns / 1e6, ev[seq[i]].verify_ns / 1e6) for i in ids if i in ver and i in seq and seq[i] in ev]
    e, a, w = zip(*P); z = [y / x for x, y, _ in P]
    print(f'{label}: n={len(P)}/{cnt} e2e p50={q_(e, .5):.3f} p99={q_(e, .99):.3f} max={max(e):.3f} >10ms={sum(x > 10 for x in e)} 最後一筆>10ms的位置={max((j for j, x in enumerate(e) if x > 10), default=None)}；age p50={q_(a, .5):.3f}；比例 p5/p50/p95={q_(z, .05):.3f}/{q_(z, .5):.3f}/{q_(z, .95):.3f}；verify_ns p50={q_(w, .5):.3f}', flush=True)
try:
    spin(3); [(send(), spin(.05)) for _ in range(20)]
    if sys.argv[1] == 'load':
        for r in range(3): block(f'無負載 {r}', 100, 0); block(f'burn8  {r}', 100, 8)
    else:
        for ms in (300, 700, 700, 1500, 2000):
            s.send_signal(signal.SIGSTOP); i = send(); spin(ms / 1e3); s.send_signal(signal.SIGCONT); spin(5)
            e = ev.get(seq.get(i))
            print(f'signer 暫停 {ms} ms：真實延遲 {(ver[i] - sent[i]) / 1e6 if i in ver else None} ms，age_ns {e.age_ns / 1e6 if e else None} ms，result_code {e.result_code if e else None}，已發佈到 verified：{i in ver}')
finally:
    for p in (s, v): p.send_signal(signal.SIGCONT); p.terminate(); p.wait()
