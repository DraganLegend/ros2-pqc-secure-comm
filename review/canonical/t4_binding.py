"""T4 真實 signer_node 與兩個 verifier_node：簽章中的 topic_name 是否綁定實際 topic；以及 NaN 的完整路徑。"""
import math, sys
from common import *
rclpy.init()
n = Node('t4'); q = QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE)


def spin(cond, t):
    end = time.monotonic() + t
    while not cond() and time.monotonic() < end:
        rclpy.spin_once(n, timeout_sec=0.02)
    return cond()


def node(kind, robot, style, extra=()):
    pkg, name = ('ros2_pqc_signer', 'signer_node') if kind == 's' else ('ros2_pqc_verifier', 'verifier_node')
    a = [exe(pkg, name), '--ros-args']
    a += ['-p', f'private_key_path:={KEYS}/signer/mldsa44_private.key'] if kind == 's' else ['-p', f'trust_store_path:={TRUST}']
    for t in ('/cmd_vel/signed', '/cmd_vel/verified', '/pqc/verify_event'):
        a += ['-r', f'{t}:=/{robot}{t}']
    if style == 'remap':
        a += ['-r', f'/cmd_vel/raw:=/{robot}/cmd_vel/raw']
    elif style == 'namespace':
        a += ['-r', f'__ns:=/{robot}', '-p', 'topic_name:=cmd_vel/raw']
    elif style == 'param':
        a += ['-p', f'topic_name:=/{robot}/cmd_vel/raw']
    return subprocess.Popen(a + list(extra), stdout=open('/tmp/t4.log', 'ab'), stderr=subprocess.STDOUT)


for style in ('remap', 'namespace', 'param'):
    A, B = f'robot_a_{style}', f'robot_b_{style}'
    procs = [node('s', A, style), node('v', A, style), node('v', B, style)]
    cap, ev, out = [], {A: [], B: []}, {A: [], B: []}
    subs = [n.create_subscription(SignedTwist, f'/{A}/cmd_vel/signed', cap.append, q)]
    for r in (A, B):
        subs.append(n.create_subscription(VerificationEvent, f'/{r}/pqc/verify_event', ev[r].append, q))
        subs.append(n.create_subscription(Twist, f'/{r}/cmd_vel/verified', out[r].append, q))
    raw = n.create_publisher(Twist, f'/{A}/cmd_vel/raw', q)
    inj = n.create_publisher(SignedTwist, f'/{B}/cmd_vel/signed', q)
    ready = spin(lambda: raw.get_subscription_count() == 1 and inj.get_subscription_count() == 1
                 and all(n.count_publishers(f'/{r}/{t}') == 1 for r in (A, B) for t in ('pqc/verify_event', 'cmd_vel/verified'))
                 and n.count_subscribers(f'/{A}/cmd_vel/signed') == 2, 20)
    spin(lambda: False, 1)
    t = Twist(); t.linear.x = 1.25
    raw.publish(t)
    spin(lambda: cap and ev[A], 5)
    if cap:
        inj.publish(cap[0])       # 攻擊者把 robot_a 的訊息原封不動送到 robot_b
        spin(lambda: ev[B], 5); spin(lambda: False, .2)
    print(f'[{style}] ready={ready} robot_a: {show(ev[A][0] if ev[A] else None, out[A] or None)}')
    print(f'[{style}] 轉送到 robot_b: {show(ev[B][0] if ev[B] else None, out[B] or None)} linear.x={out[B][0].linear.x if out[B] else None}')
    if style == 'remap':
        for v in (math.nan, math.inf):
            ev[A].clear(); out[A].clear(); t.linear.x = v; raw.publish(t)
            spin(lambda: ev[A] and out[A], 5)
            print(f'[raw->signer->verifier] 輸入 {v}: {show(ev[A][0] if ev[A] else None, out[A] or None)} 輸出 linear.x={out[A][0].linear.x if out[A] else None}')
    for p in procs:
        p.terminate(); p.wait(10)
    for s in subs:
        n.destroy_subscription(s)
