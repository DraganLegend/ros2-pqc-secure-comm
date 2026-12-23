#!/usr/bin/env python3
"""真正的產品執行檔，以 libfaketime 讓每個行程各有自己的牆鐘（模擬不同主機）。
攻擊端沒有私鑰，只旁聽與重送；只有 x2 需要扣留（signer 輸出改到 /tx）。用法：e2e.py <情境>"""
import os
import signal
import subprocess
import sys
import threading
import time

import rclpy
from geometry_msgs.msg import Twist
from rclpy.executors import SingleThreadedExecutor
from rclpy.parameter import Parameter
from rcl_interfaces.srv import GetParameters, SetParameters, SetParametersAtomically
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent

FT = '/usr/lib/x86_64-linux-gnu/faketime/libfaketime.so.1'
CODE = {0: 'OK', 5: 'REPLAY', 6: 'EXPIRED', 8: 'INTERNAL'}
SCEN = sys.argv[1]
TX = '/tx' if SCEN == 'x2' else '/cmd_vel/signed'

if SCEN == '_cmd':                       # commander：每行一個 linear.x
    rclpy.init()
    n = rclpy.create_node('commander')
    p = n.create_publisher(Twist, '/cmd_vel/raw', 10)
    threading.Thread(target=rclpy.spin, args=(n,), daemon=True).start()
    for line in sys.stdin:
        m = Twist()
        m.linear.x = float(line)
        p.publish(m)
        with open('/tmp/cmd_clock', 'a') as h:
            h.write(f'{time.time() - time.monotonic():.3f}\n')
    os._exit(0)

rclpy.init()
node = rclpy.create_node('probe')
ev, tx, out, procs, seen = [], [], [], [], set()


def on_tx(m):
    k = (m.sequence, m.source_stamp.sec, m.source_stamp.nanosec)
    if k not in seen:
        seen.add(k)
        tx.append(m)


node.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: ev.append(
    (time.time(), m.sequence, CODE.get(m.result_code, m.result_code), m.reason)), 100)
node.create_subscription(SignedTwist, TX, on_tx, 100)
node.create_subscription(Twist, '/cmd_vel/verified', lambda m: out.append(m.linear.x), 100)
inj = node.create_publisher(SignedTwist, '/cmd_vel/signed', 10)
ex = SingleThreadedExecutor()
ex.add_node(node)
threading.Thread(target=ex.spin, daemon=True).start()


def clock(name, off):
    path = f'/tmp/off-{name}'
    with open(path + '.new', 'w') as h:
        h.write(f'{off:+.3f}s\n')
    os.replace(path + '.new', path)


def start(kind, host, **params):
    env = {**os.environ, 'LD_PRELOAD': FT, 'FAKETIME_DONT_FAKE_MONOTONIC': '1', 'FAKETIME_NO_CACHE': '1',
           'FAKETIME_TIMESTAMP_FILE': f'/tmp/off-{host}'}
    if kind == 'commander':
        a = [sys.executable, os.path.abspath(__file__), '_cmd']
    else:
        a = [f'/ros2_ws/install/ros2_pqc_{kind}/lib/ros2_pqc_{kind}/{kind}_node', '--ros-args']
        base = {'private_key_path': '/tmp/keys/signer/mldsa44_private.key'} if kind == 'signer' else \
            {'trust_store_path': '/tmp/keys/trust/trust_store.yaml'}
        for k, v in {**base, **params}.items():
            a += ['-p', f'{k}:={v}']
        if kind == 'signer':
            a += ['-r', f'/cmd_vel/signed:={TX}']
    p = subprocess.Popen(a, env=env, stdin=subprocess.PIPE if kind == 'commander' else None,
                         stderr=open(f'/tmp/{kind}.log', 'a'), text=True)
    procs.append(p)
    time.sleep(2.5)
    return p


def cmd(c, x):
    """送一筆，回傳 verifier 判定；沒有產生事件則為 NO_EVENT。"""
    k = len(ev)
    c.stdin.write(f'{x}\n')
    c.stdin.flush()
    time.sleep(.25)
    return ev[-1][2] if len(ev) > k else 'NO_EVENT'


def inject(m):
    k = len(ev)
    inj.publish(m)
    time.sleep(.25)
    return ev[-1][2] if len(ev) > k else 'NO_EVENT'


def until_ok(c, limit):
    t, r = time.time(), []
    while time.time() - t < limit:
        r.append(cmd(c, 1))
        if r[-1] == 'OK':
            return f'{time.time() - t:.1f} s 後恢復；期間 { {k: r.count(k) for k in set(r)} }'
    return f'{limit} s 未恢復；{ {k: r.count(k) for k in set(r)} }'


def warnings(kind):
    return [ln.split(']: ')[-1].strip() for ln in open(f'/tmp/{kind}.log') if 'WARN' in ln or 'ERROR' in ln][-2:]


def g1():
    """P1-02：連續三次只重啟 signer（SIGKILL、SIGINT、SIGTERM）。"""
    c, s, _ = start('commander', 'a'), start('signer', 'a'), start('verifier', 'b')
    for i in range(40):
        cmd(c, i) if i < 3 else (c.stdin.write('1\n'), c.stdin.flush(), time.sleep(.02))
    r = []
    for sg in (signal.SIGKILL, signal.SIGINT, signal.SIGTERM):
        s.send_signal(sg)
        s.wait(10)
        s = start('signer', 'a')
        r.append((sg.name, [cmd(c, 1) for _ in range(4)]))
    return r


def g4():
    """P1-04：兩種參數服務、兩個節點，設定後讀回 use_sim_time。"""
    start('signer', 'a')
    start('verifier', 'b')
    r = []
    for n in ('ros2_pqc_signer', 'ros2_pqc_verifier'):
        p = Parameter('use_sim_time', value=True).to_parameter_msg()
        for srv, name in ((SetParameters, 'set_parameters'), (SetParametersAtomically, 'set_parameters_atomically')):
            cl = node.create_client(srv, f'/{n}/{name}')
            cl.wait_for_service(5)
            x = cl.call(srv.Request(parameters=[p]))
            r.append((n[9:], name, (x.results[0] if hasattr(x, 'results') else x.result).successful))
        g = node.create_client(GetParameters, f'/{n}/get_parameters')
        g.wait_for_service(5)
        r.append((n[9:], 'use_sim_time', g.call(GetParameters.Request(names=['use_sim_time'])).values[0].bool_value))
        r.append((n[9:], '訂閱 /clock', node.count_subscribers('/clock')))
    return r


def g16():
    """P1-16：signer 停頓 2 s。"""
    c, s, _ = start('commander', 'a'), start('signer', 'a'), start('verifier', 'b')
    a = cmd(c, 1)
    s.send_signal(signal.SIGSTOP)
    c.stdin.write('7\n')
    c.stdin.flush()
    time.sleep(2)
    s.send_signal(signal.SIGCONT)
    time.sleep(.5)
    return a, '停頓期間的命令是否轉送', 7.0 in out, '其後', cmd(c, 1), warnings('signer')


def stop():
    """自訂 executor 下，signer 閒置與有流量時能否正常結束（各 4 次）。"""
    c, r = start('commander', 'a'), []
    for busy in (False, True):
        for sg in (signal.SIGINT, signal.SIGTERM) * 2:
            p = start('signer', 'a')
            if busy:
                for _ in range(20):
                    c.stdin.write('1\n')
                c.stdin.flush()
            p.send_signal(sg)
            t = time.time()
            try:
                p.wait(8)
                r.append((busy, sg.name, p.returncode, round(time.time() - t, 2)))
            except subprocess.TimeoutExpired:
                p.kill()
                r.append((busy, sg.name, 'HANG', 8))
    return r


def x1():
    """X1：signer 主機快 6 s。攻擊者只旁聽，6 s 後重送。"""
    clock('a', 6)
    c = start('commander', 'a')
    start('signer', 'a')
    start('verifier', 'b')
    a = cmd(c, 7)
    m, t = tx[-1], time.time()
    time.sleep(6)
    return '送出時', a, f'{time.time() - t:.1f} s 後重送', inject(m), 'verified', out


def x2():
    """X2：signer 快 80 ms，verifier 倒退 5 s，扣留最後一筆。"""
    clock('a', .08)
    c = start('commander', 'a')
    start('signer', 'a')
    start('verifier', 'b')
    cmd(c, 0)
    a = inject(tx[-1])
    c.stdin.write('7\n')
    c.stdin.flush()
    end = time.time() + 1
    while len(tx) < 2 and time.time() < end:
        time.sleep(.001)
    m = tx[-1]
    clock('b', -5)
    inj.publish(tx[0])                                  # 任何流量都會觸發倒退檢查
    t = time.time()
    time.sleep(.3)
    b = inject(m)
    time.sleep(max(0, 5.1 - (time.time() - t)))
    return '正常', a, '倒退後立即', b, f'{time.time() - t:.1f} s 後放行', inject(m), 'verified', out


def x3():
    """X3：signer 主機曾快 15 s（約 1 s）後校正；之後只重啟 signer。verifier 時鐘一直正確。"""
    c, s, _ = start('commander', 'a'), start('signer', 'a'), start('verifier', 'b')
    r = [cmd(c, 1)]
    clock('a', 15)
    time.sleep(.3)
    r.append(cmd(c, 1))
    clock('a', 0)
    time.sleep(.3)
    r.append(cmd(c, 1))
    t = time.time()
    s.send_signal(signal.SIGKILL)
    s.wait()
    start('signer', 'a')
    return r, f'重啟耗時 {time.time() - t:.1f} s，之後', until_ok(c, 30)


def x5():
    """X5：只有 verifier 主機時鐘曾快 15 s（約 1.5 s），隨即校正。"""
    c = start('commander', 'a')
    start('signer', 'a')
    start('verifier', 'b')
    a = cmd(c, 1)
    clock('b', 15)
    time.sleep(1.5)
    clock('b', 0)
    return a, until_ok(c, 30), warnings('verifier')


def x6():
    """X6：commander 主機慢 700 ms，signer 與 verifier 時鐘正確，沒有延遲。"""
    clock('c', -.7)
    c = start('commander', 'c')
    start('signer', 'a')
    start('verifier', 'b')
    # 直接取出 DDS 來源時間，確認模擬的偏移真的生效
    n2 = rclpy.create_node('raw_tap')
    sub = n2.create_subscription(Twist, '/cmd_vel/raw', lambda m: None, 10)
    time.sleep(1)
    r, lag, py = [], [], []
    for _ in range(10):
        r.append(cmd(c, 1))
        with sub.handle:
            got = sub.handle.take_message(Twist, False)
        if got:
            lag.append(round((time.time_ns() - got[1]['source_timestamp']) / 1e6 - 250))
    py = [round((float(x) - (time.time() - time.monotonic())) * 1000) for x in open('/tmp/cmd_clock')]
    return r, 'raw 來源時間落後(ms，約)', lag, 'commander Python 時鐘偏移(ms)', sorted(set(py)), warnings('signer')


def x8():
    """X8：verifier 停機期間時鐘倒退 20 s（預設無狀態檔），攻擊者依原節奏重送舊錄音。"""
    c = start('commander', 'b')
    s, v = start('signer', 'b'), start('verifier', 'b')
    rec = []
    for i in range(20):
        cmd(c, 100 + i) if i == 0 else (c.stdin.write(f'{100 + i}\n'), c.stdin.flush(), time.sleep(.1))
    time.sleep(.3)
    rec = list(tx)
    n = len(out)
    for p in (v, s):
        p.send_signal(signal.SIGINT)
        p.wait(10)
    back = 9.0
    stamps = [m.source_stamp.sec + m.source_stamp.nanosec / 1e9 for m in rec]
    off = -(time.time() - stamps[0] + back)
    clock('b', off)
    start('verifier', 'b')
    for st, m in zip(stamps, rec):
        time.sleep(max(0, st - (time.time() + off)))
        inj.publish(m)
    time.sleep(.5)
    return f'錄到 {len(rec)}，重啟前執行 {n}，重放後再次執行 {len(out) - n}'


for h in 'abc':
    clock(h, 0)
print(f'[{SCEN}] {globals()[SCEN].__doc__.strip()}', flush=True)
print('   ', *(r if isinstance(r := globals()[SCEN](), tuple) else (r,)), flush=True)
for p in procs:
    if p.poll() is None:
        p.kill()
os._exit(0)
