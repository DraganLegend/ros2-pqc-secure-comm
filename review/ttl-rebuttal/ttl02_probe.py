#!/usr/bin/env python3
"""獨立反駁探針，聚焦 TTL-02。不改產品碼，攻擊端無私鑰。
目的：把『use_sim_time 關掉 TTL』與原報告的『重啟+重放』拆開，並逐步記錄每個攻擊動作需要什麼權限。
用法：容器內 ttl02_probe.py <keys_dir>"""
import signal, subprocess, sys, time
import rclpy
from geometry_msgs.msg import Twist
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent

KEYS = sys.argv[1]
NAMES = {0: 'OK', 3: 'DIGEST_MISMATCH', 4: 'SIG_INVALID', 5: 'REPLAY', 6: 'EXPIRED', 8: 'INTERNAL'}
S = 1_000_000_000
procs = []
rclpy.init()
node = rclpy.create_node('nokey_attacker')               # 普通節點，從未載入任何金鑰
qos = QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE)
cap, ev, ver = [], [], []
node.create_subscription(SignedTwist, '/tx', cap.append, qos)          # 只訂閱簽章後路段
node.create_subscription(VerificationEvent, '/pqc/verify_event', ev.append, qos)
node.create_subscription(Twist, '/cmd_vel/verified', lambda m: ver.append(m.linear.x), qos)
raw = node.create_publisher(Twist, '/cmd_vel/raw', qos)
sig = node.create_publisher(SignedTwist, '/cmd_vel/signed', qos)

def spin(s):
    end = time.monotonic() + s
    while time.monotonic() < end: rclpy.spin_once(node, timeout_sec=0.01)
def until(c, w, s=10):
    end = time.monotonic() + s
    while not c():
        if time.monotonic() > end: raise SystemExit('timeout ' + w)
        rclpy.spin_once(node, timeout_sec=0.01)
def start(kind):
    exe = f'/ros2_ws/install/ros2_pqc_{kind}/lib/ros2_pqc_{kind}/{kind}_node'
    key = ('-p', f'private_key_path:={KEYS}/signer/mldsa44_private.key', '-r', '/cmd_vel/signed:=/tx') \
        if kind == 'signer' else ('-p', f'trust_store_path:={KEYS}/trust/trust_store.yaml')
    p = subprocess.Popen([exe, '--ros-args', *key]); procs.append(p)
    until(lambda: f'ros2_pqc_{kind}' in node.get_node_names(), kind); spin(1.0); return p
def sign(x):
    n = len(cap); t = Twist(); t.linear.x = x; raw.publish(t)
    until(lambda: len(cap) > n, 'signed'); return cap[-1]
def deliver(m, label):
    n, f = len(ev), len(ver); sig.publish(m); until(lambda: len(ev) > n, 'event'); spin(0.2)
    e = ev[-1]; r = NAMES.get(e.result_code, e.result_code)
    print(f'  {label}: seq={e.sequence} -> {r} reported_age={e.age_ns/1e6:.1f}ms forwarded={len(ver)-f}', flush=True)
    return r
def cli(*a):
    r = subprocess.run(['ros2', *a], capture_output=True, text=True, timeout=30)
    print(f'  $ ros2 {" ".join(a)}\n    {(r.stdout+r.stderr).strip()}', flush=True)
    return (r.stdout + r.stderr)

res = {}
try:
    start('signer'); start('verifier')
    print('== 權限：無金鑰節點能否操作 verifier 的參數服務 ==')
    d = cli('param', 'describe', '/ros2_pqc_verifier', 'use_sim_time')
    res['param_readable'] = 'Type' in d or 'boolean' in d.lower()
    res['param_not_readonly'] = 'read only: false' in d.lower() or 'Read only: False' in d

    print('== 基準：TTL 正常運作（同一行程，無重啟）==')
    fresh = sign(0.2); spin(3)
    res['withheld_3s_before'] = deliver(fresh, 'A 扣留 3 秒（攻擊前）')   # 期望 EXPIRED，且不推進 window

    print('== 僅切 use_sim_time=true，不發 /clock、不重啟、不重放舊 session ==')
    cli('param', 'set', '/ros2_pqc_verifier', 'use_sim_time', 'true')
    res['same_msg_after'] = deliver(fresh, 'A 同一筆、同樣老、僅多了 use_sim_time')  # 期望 OK
    newm = sign(0.9); spin(4)
    res['brand_new_withheld_4s'] = deliver(newm, 'B 全新一筆、扣留 4 秒')             # 期望 OK → TTL 對新流量也關閉
    legit = sign(0.1)
    res['fresh_realtime_msg'] = deliver(legit, 'C 全新即時一筆')                       # 期望 OK（age 回報 0）

    print('== 還原 use_sim_time=false，TTL 是否恢復 ==')
    cli('param', 'set', '/ros2_pqc_verifier', 'use_sim_time', 'false')
    old2 = sign(0.3); spin(3)
    res['recovered_after_false'] = deliver(old2, 'D 還原後扣留 3 秒')                  # 期望 EXPIRED
finally:
    for p in procs:
        if p.poll() is None: p.send_signal(signal.SIGINT); p.wait(10)
print('SUMMARY', res, flush=True)
exp = dict(param_readable=True, withheld_3s_before='EXPIRED', same_msg_after='OK',
           brand_new_withheld_4s='OK', fresh_realtime_msg='OK', recovered_after_false='EXPIRED')
ok = all(res.get(k) == v for k, v in exp.items())
print('TTL02-PROBE', 'AS-PREDICTED (TTL 被 use_sim_time 關閉，與重啟/重放無關)' if ok else f'DIVERGENT {[(k,res.get(k),v) for k,v in exp.items() if res.get(k)!=v]}')
sys.exit(0 if ok else 1)
