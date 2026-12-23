#!/usr/bin/env python3
"""反駁「節點重啟狀態」報告用的獨立測試，不使用原作者的 harness。
啟動真正的產品節點。攻擊端沒有私鑰，只訂閱與重送。用法：rebut.py <情境> [參數...]"""
import os
import shutil
import signal
import statistics
import subprocess
import sys
import threading
import time

import rclpy
from geometry_msgs.msg import Twist
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent

CODE = {0: 'OK', 1: 'SCHEMA', 3: 'DIGEST', 4: 'SIG_INVALID', 5: 'REPLAY', 6: 'EXPIRED', 7: 'KEY_NOT_TRUSTED',
        8: 'INTERNAL'}
KEYS = '/tmp/keys'
FT = '/usr/lib/x86_64-linux-gnu/faketime/libfaketime.so.1'
SIG = {'INT': signal.SIGINT, 'KILL': signal.SIGKILL, 'TERM': signal.SIGTERM}
QOS = QoSProfile(depth=1000, reliability=ReliabilityPolicy.RELIABLE)


def log(*a):
    print(*a, flush=True)


class Lab:
    def __init__(self):
        rclpy.init()
        self.n = rclpy.create_node('rebuttal')
        self.ev, self.tx, self.out, self.procs = [], [], [], []
        self.x = 0
        self.own = set()
        self.n.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: self.ev.append(
            (time.time(), m.sequence, CODE.get(m.result_code, m.result_code), m.age_ns / 1e6)), QOS)
        self.n.create_subscription(SignedTwist, '/cmd_vel/signed', self._tx, QOS)
        self.n.create_subscription(Twist, '/cmd_vel/verified', lambda m: self.out.append(m.linear.x), QOS)
        self.raw = self.n.create_publisher(Twist, '/cmd_vel/raw', 10)
        self.inj = self.n.create_publisher(SignedTwist, '/cmd_vel/signed', 10)
        self.ex = SingleThreadedExecutor()
        self.ex.add_node(self.n)
        threading.Thread(target=self.ex.spin, daemon=True).start()

    def _tx(self, m):
        k = (m.sequence, m.source_stamp.sec, m.source_stamp.nanosec)
        if k not in self.own:
            self.own.add(k)
            self.tx.append((time.time(), m))

    def start(self, kind, env=None, **params):
        args = [f'/ros2_ws/install/ros2_pqc_{kind}/lib/ros2_pqc_{kind}/{kind}_node', '--ros-args']
        base = {'private_key_path': f'{KEYS}/signer/mldsa44_private.key'} if kind == 'signer' else \
            {'trust_store_path': f'{KEYS}/trust/trust_store.yaml'}
        for k, v in {**base, **params}.items():
            args += ['-p', f'{k}:={v}']
        p = subprocess.Popen(args, env={**os.environ, **(env or {})}, stderr=open('/tmp/node.log', 'a'))
        self.procs.append(p)
        return p

    def send(self, n, hz):
        nxt = time.time()
        for _ in range(n):
            t = Twist()
            t.linear.x = float(self.x)
            self.x += 1
            self.raw.publish(t)
            nxt += 1 / hz
            time.sleep(max(0, nxt - time.time()))

    def up(self, timeout=10, hz=20):
        """送 raw，直到出現新的 verifier event；回傳花費秒數或 None。"""
        t = time.time()
        while time.time() - t < timeout:
            self.send(1, hz)
            if self.ev and self.ev[-1][0] > t:
                return time.time() - t
        return None

    def since(self, t):
        return [e for e in list(self.ev) if e[0] >= t]

    def end(self):
        for p in self.procs:
            if p.poll() is None:
                p.send_signal(signal.SIGCONT)
                p.send_signal(signal.SIGINT)
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()


def count(evs):
    c = {}
    for e in evs:
        c[e[2]] = c.get(e[2], 0) + 1
    return c


def kill(p, sig):
    p.send_signal(sig)
    p.wait(10)


def r01(b):
    """R-01：停擺是否等於「重啟前的運行時間」？改變重啟次數與頻率。"""
    s, v = b.start('signer'), b.start('verifier')
    b.up()
    b.send(300, 100)
    time.sleep(.3)
    log('  第 1 段 highest seq', max(e[1] for e in b.ev))

    def outage(hz, label, stop_after=None):
        nonlocal s
        kill(s, signal.SIGKILL)
        t = time.time()
        s = b.start('signer')
        sent = 0
        while time.time() - t < 60:
            b.send(1, hz)
            sent += 1
            e = b.since(t)
            if any(x[2] == 'OK' for x in e) or (stop_after and len(e) >= stop_after):
                break
        time.sleep(.3)
        e = b.since(t)
        rej = [x for x in e if x[2] == 'REPLAY']
        ok = [x for x in e if x[2] == 'OK']
        log(f'  {label} (rate {hz} Hz): 拒收 {len(rej)} 筆, 首個 OK seq={ok[0][1] if ok else None}, '
            f'歷時 {(ok[0][0] if ok else rej[-1][0]) - rej[0][0]:.1f}s')
    outage(100, '第 2 段：只跑約 20 筆就再重啟', 20)
    outage(100, '第 3 段：前一段只跑約 0.2 s')
    outage(25, '第 4 段：改用較低頻率')


def r01long(b):
    """R-01 外推：一小時 20 Hz = 72,000 筆，直接跑產品 ReplayWindow；另跑 e2e 3000 筆。"""
    from ros2_pqc_crypto.replay_window import ReplayWindow
    w = ReplayWindow(64)
    for i in range(72000):
        assert w.check_and_update('s', 'k', i)
    n = 0
    while not w.check_and_update('s', 'k', n):
        n += 1
    log(f'  ReplayWindow 接受 72000 筆後從 0 重來：拒收 {n} 筆 = {n / 20 / 60:.1f} 分鐘 @20 Hz')
    s, v = b.start('signer'), b.start('verifier')
    b.up()
    b.send(3000, 250)
    time.sleep(.5)
    h = max(e[1] for e in b.ev)
    kill(s, signal.SIGKILL)
    t = time.time()
    s = b.start('signer')
    while time.time() - t < 40 and not any(e[2] == 'OK' for e in b.since(t)):
        b.send(1, 250)
    time.sleep(.3)
    e = b.since(t)
    log(f'  e2e H={h}: {count(e)} 首個 OK seq={next((x[1] for x in e if x[2] == "OK"), None)}')


def r02(b, sig, delay, n):
    """R-02：signer 以 20 Hz 不中斷；攻擊者每 5 ms 重送舊 verifier 接受的最後一筆。"""
    s, v = b.start('signer'), b.start('verifier')
    b.up()
    win, stuck, ready, ages, first, shut = 0, 0, [], [], [], []
    for _ in range(int(n)):
        b.send(8, 20)
        ts = time.time()
        v.send_signal(SIG[sig])
        stop = threading.Event()
        feeder = threading.Thread(target=lambda: [b.send(1, 20) for _ in iter(stop.is_set, True)])
        feeder.start()
        v.wait(10)
        t0 = time.time()
        shut.append(t0 - ts)
        time.sleep(.02)
        oks = [e for e in list(b.ev) if e[2] == 'OK' and e[0] <= t0 + .02]
        # 只採用真的轉送過的最後一筆
        vic = [m for _, m in b.tx if m.sequence == oks[-1][1]][-1]
        time.sleep(float(delay))
        v = b.start('verifier')
        got = None
        while time.time() - t0 < 1.5 + float(delay):
            b.inj.publish(vic)
            time.sleep(.005)
        first += [e[3] for e in b.since(t0 + .02) if e[1] == vic.sequence][:1]
        for e in b.since(t0 + .02):
            if e[1] == vic.sequence and e[2] == 'OK':
                got = e
                break
        ne = [e for e in b.since(t0 + .02)]
        stop.set()
        feeder.join()
        if ne:
            ready.append(ne[0][0] - t0)
        if got:
            win += 1
            ages.append(got[3])
        elif not ne and b.up(6) is None:
            stuck += 1
            kill(v, signal.SIGINT)
            v = b.start('verifier')
            if b.up(10) is None:
                log('  重啟後仍不通，提前結束')
                break
    log(f'  {sig} delay={delay}: 重放成功 {win}/{n}; 1.5 s 內就緒 {len(ready)}/{n}; 6 s 仍不通 {stuck}; '
        f'就緒中位數 {statistics.median(ready) if ready else float("nan"):.3f}s; '
        f'關閉耗時中位數 {statistics.median(shut):.3f}s; 重放訊息首次被判定時 age 中位數 '
        f'{statistics.median(first) if first else float("nan"):.0f} ms (min {min(first, default=0):.0f}); 成功時 age {min(ages, default=0):.0f}-{max(ages, default=0):.0f} ms; '
        f'verified 重複 {len(b.out) - len(set(b.out))}')


def r03(b):
    """R-03：用 libfaketime 改 verifier 的 CLOCK_REALTIME（非原作者的 rcutils shim）。"""
    f = '/tmp/off'

    def off(x):
        with open(f, 'w') as h:
            h.write(x + '\n')
    env = dict(LD_PRELOAD=FT, FAKETIME_DONT_FAKE_MONOTONIC='1', FAKETIME_NO_CACHE='1', FAKETIME_TIMESTAMP_FILE=f)
    off('+0s')
    s, v = b.start('signer'), b.start('verifier', env)
    b.up()
    b.send(80, 50)
    v.send_signal(signal.SIGSTOP)          # 造出從未被接受的尾端訊息
    b.send(5, 50)
    time.sleep(1)
    v.send_signal(signal.SIGCONT)
    time.sleep(.5)
    log('  錄製階段', count(b.ev))
    lost = {e[1] for e in b.ev if e[2] == 'EXPIRED'}
    kill(s, signal.SIGINT)
    old = [m for _, m in b.tx]
    time.sleep(2)

    def replay(label, msgs):
        t = time.time()
        for m in msgs:
            b.inj.publish(m)
            time.sleep(.01)
        time.sleep(.3)
        log(f'  {label}: {count(b.since(t))}')
    unseen = [m for m in old if m.sequence in lost]
    replay('時鐘正常、未重啟、未曾接受的訊息', unseen)
    off('-3600s')
    replay('倒退 1h、未重啟、已接受過的訊息', [m for m in old if m.sequence not in lost])
    replay('倒退 1h、未重啟、未曾接受的訊息', unseen)
    off('+0s')
    kill(v, signal.SIGINT)
    v = b.start('verifier', env)
    time.sleep(2)
    replay('時鐘正常、已重啟', old)
    kill(v, signal.SIGINT)
    off('-1s')
    v = b.start('verifier', env)
    time.sleep(2)
    replay('只倒退 1 s（時鐘仍晚於錄製時間）、已重啟', old)
    kill(v, signal.SIGINT)
    off('-3600s')
    v = b.start('verifier', env)
    time.sleep(2)
    n = len(b.out)
    replay('倒退 1h、已重啟', old)
    log('  verified 新增', len(b.out) - n)


def r04(b, n):
    """R-04：預設 TTL 500 ms，兩端 SIGKILL 後立刻重啟，攻擊者重送最後一筆。"""
    s, v = b.start('signer'), b.start('verifier')
    b.up()
    for i in range(int(n)):
        b.send(130, 100)
        time.sleep(.05)
        t = time.time()
        last = [e for e in b.ev if e[2] == 'OK'][-1][1]
        vic = [m for _, m in b.tx if m.sequence == last][-1]
        kill(s, signal.SIGKILL)
        kill(v, signal.SIGKILL)
        s, v = b.start('signer'), b.start('verifier')
        while time.time() - t < 1.2:
            b.inj.publish(vic)
            time.sleep(.005)
        hit = any(e[1] == last and e[2] == 'OK' for e in b.since(t))
        t = time.time()
        b.send(last + 30, 100)
        time.sleep(.3)
        e = [x for x in b.since(t)]
        log(f'  第 {i + 1} 次: H={last} 重放接受={hit} 新 session {count(e)} '
            f'首個 OK seq={next((x[1] for x in e if x[2] == "OK"), None)}')


def r05(b):
    """R-05：兩個 verifier。"""
    b.start('signer')
    b.start('verifier')
    b.up()
    b.start('verifier')
    time.sleep(2)
    n = len(b.out)
    b.send(20, 20)
    time.sleep(.3)
    got = b.out[n:]
    log(f'  送 20 筆，收到 {len(got)} 筆，相異 {len(set(got))}')


def keys(b):
    """R-07、R-08：檔案缺失、撤銷、金鑰損毀。"""
    pub = f'{KEYS}/trust/' + [f for f in os.listdir(f'{KEYS}/trust') if not f.endswith('.yaml')][0]
    trust, prv = f'{KEYS}/trust/trust_store.yaml', f'{KEYS}/signer/mldsa44_private.key'
    log('  公鑰檔', pub)

    def probe(label):
        t, k = time.time(), len(b.tx)
        b.send(10, 50)
        time.sleep(.3)
        log(f'  {label}: signed={len(b.tx) - k} {count(b.since(t))}')

    def re(kind, p):
        kill(p, signal.SIGINT)
        q = b.start(kind)
        time.sleep(2)
        return q
    s, v = b.start('signer'), b.start('verifier')
    b.up()
    probe('基準')
    os.rename(pub, pub + '.x')
    probe('執行中移走公鑰檔（不重啟）')
    v = re('verifier', v)
    probe('公鑰檔缺失時啟動 verifier')
    os.rename(pub + '.x', pub)
    probe('公鑰檔恢復（不重啟）')
    os.rename(trust, trust + '.x')
    v = re('verifier', v)
    probe('trust_store.yaml 缺失時啟動')
    os.rename(trust + '.x', trust)
    probe('trust_store.yaml 恢復（不重啟）')
    v = re('verifier', v)
    txt = open(trust).read()
    assert 'enabled: true' in txt
    open(trust, 'w').write(txt.replace('enabled: true', 'enabled: false'))
    probe('enabled: false（不重啟）')
    v = re('verifier', v)
    probe('enabled: false（重啟後）')
    open(trust, 'w').write(txt)
    v = re('verifier', v)
    os.rename(prv, prv + '.x')
    s = re('signer', s)
    probe('私鑰缺失時啟動 signer')
    os.rename(prv + '.x', prv)
    probe('私鑰恢復（不重啟）')
    good = open(prv, 'rb').read()
    for name, bad in (('全 0、長度正確', bytes(len(good))),
                      ('翻轉中段 1 byte', good[:1200] + bytes([good[1200] ^ 1]) + good[1201:])):
        open(prv, 'wb').write(bad)
        s = re('signer', s)
        probe(f'私鑰{name}')
        log('    signer 存活', s.poll() is None)
    open(prv, 'wb').write(good)
    kill(v, signal.SIGINT)
    v = b.start('verifier')
    s = re('signer', s)
    b.send(40, 50)
    subprocess.run(['ros2', 'run', 'ros2_pqc_crypto', 'pqc_generate_demo_keys', '--keys-dir', KEYS, '--overwrite'],
                   check=True, capture_output=True)
    probe('同 key_id 換鑰，都不重啟')
    s = re('signer', s)
    t = time.time()
    b.send(110, 50)
    time.sleep(.3)
    e = b.since(t)
    log(f'  只重啟 signer，續送 110 筆: {count(e)} 首個 OK seq={next((x[1] for x in e if x[2] == "OK"), None)}')


def r06(b, n):
    """R-06：只有產品節點與產品深度的 publisher。signer 存活，反覆 SIGKILL verifier。"""
    b.ex.remove_node(b.n)                  # 換成只聽 event、只發 raw(depth 10) 的觀察者
    b.n.destroy_node()
    b.n = rclpy.create_node('observer')
    b.raw = b.n.create_publisher(Twist, '/cmd_vel/raw', 10)
    b.n.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: b.ev.append(
        (time.time(), m.sequence, CODE.get(m.result_code), m.age_ns / 1e6)), 10)
    b.ex.add_node(b.n)
    b.start('signer')
    v = b.start('verifier')
    b.up()
    out = []
    for _ in range(int(n)):
        b.send(20, 20)
        kill(v, signal.SIGKILL)
        v = b.start('verifier')
        t = b.up(12)
        out.append(t and round(t, 2))
        if t is None:
            break
    log('  指令恢復到達 verifier 的秒數', out)


def r09(b):
    """R-09：缺號改由 DDS 路徑外的過期造成，檢查放行者的內容。"""
    from ros2_pqc_crypto.replay_window import ReplayWindow
    w = ReplayWindow(64)
    for i in range(200):
        if i not in (100, 150, 199 - 63, 199 - 64):
            w.check_and_update('s', 'k', i)
    log('  缺號 100,135,136,150；highest=199；重來時放行', [i for i in range(201) if w.check_and_update('s', 'k', i)])
    s, v = b.start('signer'), b.start('verifier')
    b.up()
    b.send(60, 50)
    v.send_signal(signal.SIGSTOP)
    b.send(4, 50)
    time.sleep(.8)
    v.send_signal(signal.SIGCONT)
    b.send(10, 50)
    time.sleep(.5)
    log('  重啟前', count(b.ev), '缺號', [e[1] for e in b.ev if e[2] != 'OK'])
    kill(s, signal.SIGKILL)
    s = b.start('signer')
    t, n = time.time(), len(b.out)
    b.send(120, 50)
    time.sleep(.3)
    e = b.since(t)
    log('  重啟後', count(e), '放行 seq', [x[1] for x in e if x[2] == 'OK'], '皆為新指令:',
        len(set(b.out)) == len(b.out))


def r10(b):
    """R-10、R-11：launch 下 signer 死亡；SIGTERM 離開碼。"""
    for sig in ('INT', 'TERM'):
        for kind in ('signer', 'verifier'):
            p = b.start(kind)
            time.sleep(2)
            kill(p, SIG[sig])
            log(f'  {kind} SIG{sig} exit={p.returncode}')
    b.ev.clear()
    b.out.clear()
    lp = subprocess.Popen(['ros2', 'launch', 'ros2_pqc_bringup', 'app_sig.launch.py', f'keys_dir:={KEYS}'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(5)
    n = len(b.out)
    pid = subprocess.run(['pgrep', '-P', str(lp.pid), '-f', 'signer_node'], capture_output=True, text=True).stdout
    os.kill(int(pid.split()[0]), signal.SIGKILL)
    time.sleep(.5)
    m = len(b.out)
    time.sleep(8)
    log(f'  launch：crash 前 {n} 筆；其後 8 s 新增 {len(b.out) - m} 筆；最後 linear.x={b.out[-1]}；launch 存活 {lp.poll() is None}')
    lp.send_signal(signal.SIGINT)
    lp.wait(15)


def quiet(b):
    """「無問題」抽查：停機期間訊息不補送、TRANSIENT_LOCAL 預存、乾淨雙重啟。"""
    from rclpy.qos import DurabilityPolicy
    s, v = b.start('signer', ttl_ms=60000), b.start('verifier')
    b.up()
    b.send(10, 50)
    time.sleep(.2)
    kill(v, signal.SIGKILL)
    k = len(b.tx)
    b.send(30, 50)
    time.sleep(.2)
    gap = [m for _, m in b.tx[k:]]
    tl = b.n.create_publisher(SignedTwist, '/cmd_vel/signed', QoSProfile(
        depth=100, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    for m in gap:
        tl.publish(m)
    t = time.time()
    v = b.start('verifier')
    time.sleep(4)
    log(f'  停機期間簽出 {len(gap)} 筆（並以 TRANSIENT_LOCAL 預存），新 verifier 收到 {len(b.since(t))} 筆')
    b.inj.publish(gap[0])
    time.sleep(.3)
    log('  對照：直接重送', count(b.since(t)))
    kill(s, signal.SIGKILL)
    kill(v, signal.SIGKILL)
    s, v = b.start('signer'), b.start('verifier')
    time.sleep(2)
    t = time.time()
    b.send(20, 50)
    time.sleep(.3)
    log('  兩者乾淨重啟', count(b.since(t)))


name, args = sys.argv[1], sys.argv[2:]
print(f'[{" ".join(sys.argv[1:])}] {globals()[name].__doc__.strip().splitlines()[0]} '
      f'transport={"UDP" if "FASTRTPS_DEFAULT_PROFILES_FILE" in os.environ else "default"}', flush=True)
lab = Lab()
try:
    globals()[name](lab, *args)
finally:
    lab.end()
    os._exit(0) if sys.exc_info()[0] is None else None
