#!/usr/bin/env python3
"""端到端情境：啟動真正的 signer_node / verifier_node 行程，攻擊端沒有私鑰。
signer 輸出 remap 到 /tx，由本程式決定何時轉送到 /cmd_vel/signed，模擬能扣留封包的 on-path 攻擊者。
simparam 情境例外：signer 直接發佈 /cmd_vel/signed，攻擊端只訂閱、重送、呼叫參數服務，不扣留封包。
用法：e2e.py <keys_dir> <scenario>"""
import os
import signal
import subprocess
import sys
import time

import rclpy
from geometry_msgs.msg import Twist
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent
from rosgraph_msgs.msg import Clock

KEYS, SCEN = sys.argv[1], sys.argv[2]
TX = '/cmd_vel/signed' if SCEN == 'simparam' else '/tx'
NAMES = {0: 'OK', 3: 'DIGEST_MISMATCH', 4: 'SIG_INVALID', 5: 'REPLAY', 6: 'EXPIRED', 8: 'INTERNAL_ERROR'}
FT = '/usr/lib/x86_64-linux-gnu/faketime/libfaketime.so.1'
S = 1_000_000_000
procs = []

rclpy.init()
node = rclpy.create_node('attacker')
qos = QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE)
captured, events, verified = [], [], []
node.create_subscription(SignedTwist, TX, captured.append, qos)
node.create_subscription(VerificationEvent, '/pqc/verify_event', events.append, qos)
node.create_subscription(Twist, '/cmd_vel/verified', lambda m: verified.append(m.linear.x), qos)
raw = node.create_publisher(Twist, '/cmd_vel/raw', qos)
sig = node.create_publisher(SignedTwist, '/cmd_vel/signed', qos)
clk = node.create_publisher(Clock, '/clock', qos)


def spin(sec):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=0.01)


def until(cond, what, sec=10):
    end = time.monotonic() + sec
    while not cond():
        if time.monotonic() > end:
            raise SystemExit(f'HARNESS FAILURE: timeout waiting for {what}')
        rclpy.spin_once(node, timeout_sec=0.01)


def start(kind, *params, fake=None):
    """直接執行 console script，讓 SIGSTOP/SIGTERM 作用在節點本身。"""
    exe = f'/ros2_ws/install/ros2_pqc_{kind}/lib/ros2_pqc_{kind}/{kind}_node'
    key = ('-p', f'private_key_path:={KEYS}/signer/mldsa44_private.key', '-r', f'/cmd_vel/signed:={TX}') \
        if kind == 'signer' else ('-p', f'trust_store_path:={KEYS}/trust/trust_store.yaml')
    env = dict(os.environ)
    if fake:
        env.update(LD_PRELOAD=FT, FAKETIME_DONT_FAKE_MONOTONIC='1', FAKETIME_NO_CACHE='1',
                   FAKETIME_TIMESTAMP_FILE=fake)
    args = [exe, '--ros-args', *key]
    for p in params:
        args += ['-p', p]
    p = subprocess.Popen(args, env=env)
    procs.append(p)
    until(lambda: f'ros2_pqc_{kind}' in node.get_node_names(), f'{kind} discovery')
    spin(1.0)
    return p


def stop(p):
    p.send_signal(signal.SIGINT)
    p.wait(10)


def sign(x):
    n = len(captured)
    t = Twist()
    t.linear.x = x
    raw.publish(t)
    until(lambda: len(captured) > n, 'signed message')
    return captured[-1]


def deliver(m, label):
    n, f = len(events), len(verified)
    sig.publish(m)
    until(lambda: len(events) > n, 'verify event')
    spin(0.2)
    e = events[-1]
    ns = m.source_stamp.sec * S + m.source_stamp.nanosec
    print(f'  {label}: seq={e.sequence} ttl_ms={m.ttl_ms} -> {NAMES.get(e.result_code, e.result_code)} '
          f'reported_age={e.age_ns / 1e6:.1f}ms harness_now-stamp={(time.time_ns() - ns) / 1e9:.1f}s '
          f'forwarded={len(verified) - f}', flush=True)
    return NAMES.get(e.result_code)


def cli(*args):
    r = subprocess.run(['ros2', *args], capture_output=True, text=True, timeout=30)
    print(f'  $ ros2 {" ".join(args)}\n    {(r.stdout + r.stderr).strip()}', flush=True)


def offset(path, text):
    with open(path, 'w') as h:
        h.write(text + '\n')
    return path


def control():
    """對照組：無偏移、ttl=500，扣留 3 秒。"""
    s, v = start('signer'), start('verifier')
    a = deliver(sign(0.1), 'prompt delivery')
    m = sign(0.2)
    spin(3)
    return a == 'OK' and deliver(m, 'withheld 3 s') == 'EXPIRED'


def skew():
    """E1：signer 時鐘快 60 秒。"""
    start('signer', fake=offset('/tmp/s', '+60s'))
    start('verifier')
    m = sign(0.2)
    spin(5)
    return deliver(m, 'signer clock +60 s, withheld 5 s (10x ttl)') == 'OK'


def ttlmax():
    """E2：signer 設 ttl_ms 最大值，verifier 是否有上限。"""
    start('signer', 'ttl_ms:=4294967295')
    start('verifier')
    m = sign(0.2)
    spin(5)
    return deliver(m, 'ttl_ms=2^32-1, withheld 5 s') == 'OK'


def reorder():
    """E3：TTL 內扣留 GO，STOP 先到，之後再放行 GO。"""
    start('signer')
    start('verifier')
    go, halt = sign(1.0), sign(0.0)
    a = deliver(halt, 'STOP (newer)')
    b = deliver(go, 'GO (older, withheld)')
    print('  /cmd_vel/verified linear.x order:', verified)
    return (a, b, verified) == ('OK', 'OK', [0.0, 1.0])


def rollback():
    """E4：verifier 系統時鐘倒退。"""
    f = offset('/tmp/v', '+0s')
    start('signer')
    start('verifier', fake=f)
    m = sign(0.2)
    spin(3)
    a = deliver(m, 'withheld 3 s')
    offset(f, '-10s')
    spin(1.5)
    return (a, deliver(m, 'same message after verifier clock steps back 10 s')) == ('EXPIRED', 'OK')


def forward():
    """E4b：verifier 時鐘往前跳，合法訊息的可用性。"""
    f = offset('/tmp/v', '+0s')
    start('signer')
    start('verifier', fake=f)
    a = deliver(sign(0.1), 'before jump')
    offset(f, '+2s')
    spin(1.5)
    return (a, deliver(sign(0.2), 'fresh message, verifier clock +2 s')) == ('OK', 'EXPIRED')


def legit(x, label):
    """正常路徑：raw -> signer -> verifier，攻擊端不介入。"""
    n = len(events)
    m = sign(x)
    until(lambda: len(events) > n, 'verify event')
    spin(0.2)
    print(f'  {label}: seq={m.sequence} -> {NAMES.get(events[-1].result_code)}', flush=True)
    return NAMES.get(events[-1].result_code)


def simparam():
    """E5：重啟前錄到的訊息，經參數服務關掉 verifier 的時鐘後重送。不需扣留封包。"""
    s, v = start('signer'), start('verifier')
    old = [sign(9.0) for _ in range(80)]
    spin(1)
    print(f'  session A: {len(old)} signed messages captured, verified={len(verified)}')
    n = len(verified)
    stop(s)
    stop(v)
    start('signer')
    start('verifier')
    a = legit(0.0, 'session B legitimate')
    b = deliver(old[79], 'session A replay before attack')
    cli('param', 'set', '/ros2_pqc_verifier', 'use_sim_time', 'true')
    c = deliver(old[79], 'session A replay after use_sim_time=true')
    d = legit(0.0, 'session B next legitimate message')
    print('  verified since restart:', verified[n:])
    return (a, b, c, d) == ('OK', 'EXPIRED', 'OK', 'REPLAY')


def simsigner():
    """E6：把 signer 的時鐘交給 /clock，取得未來時間戳的合法簽章；verifier 不動。"""
    start('signer')
    start('verifier')
    cli('param', 'set', '/ros2_pqc_signer', 'use_sim_time', 'true')
    until(lambda: clk.get_subscription_count() == 1, '/clock subscriber')
    c = Clock()
    c.clock.sec = int(time.time()) + 365 * 86400
    for _ in range(5):
        clk.publish(c)
        spin(0.1)
    m = sign(0.2)
    spin(5)
    return deliver(m, 'signer clock from attacker /clock (+365 d), withheld 5 s') == 'OK'


def rawstale():
    """E7：signer 停頓時排隊的 raw 指令，恢復後取得新時間戳。"""
    s = start('signer')
    start('verifier')
    s.send_signal(signal.SIGSTOP)
    t = Twist()
    t.linear.x = 0.7
    t0 = time.monotonic()
    raw.publish(t)
    spin(5)
    s.send_signal(signal.SIGCONT)
    until(lambda: captured, 'signed message')
    r = deliver(captured[-1], f'raw command issued {time.monotonic() - t0:.1f} s earlier')
    return r == 'OK'


def ttlparam():
    """E8：執行期修改 ttl_ms 是否生效。"""
    start('signer')
    cli('param', 'set', '/ros2_pqc_signer', 'ttl_ms', '50')
    cli('param', 'get', '/ros2_pqc_signer', 'ttl_ms')
    m = sign(0.1)
    print('  ttl_ms in next signed message:', m.ttl_ms)
    return m.ttl_ms == 500


print(f'[{SCEN}] {globals()[SCEN].__doc__.strip().splitlines()[0]}', flush=True)
try:
    ok = globals()[SCEN]()
    print(f'[{SCEN}] {"REPRODUCED / as predicted" if ok else "NOT REPRODUCED"}')
finally:
    for p in procs:
        if p.poll() is None:
            p.send_signal(signal.SIGCONT)
            p.send_signal(signal.SIGINT)
            p.wait(10)
sys.exit(0 if ok else 1)
