#!/usr/bin/env python3
"""以完全模擬的時鐘直接驅動產品 SignerNode / VerifierNode callback。
每台主機有自己的牆鐘偏移；真實時間 T 與單調時鐘一起前進，所以可在瞬間模擬數小時。
只替換時鐘、sleep 與 publisher。用法：logic.py <keys_dir>；修正前後版本都能執行。"""
import copy
import math
import sys
import types

import rclpy
from geometry_msgs.msg import Twist
from rclpy.clock import ClockType
from rclpy.time import Time
import ros2_pqc_signer.signer_node as sn
import ros2_pqc_verifier.verifier_node as vn

KEYS = sys.argv[1]
S, MS = 10**9, 10**6
CODE = {0: 'OK', 1: 'SCHEMA', 3: 'DIGEST', 4: 'SIG', 5: 'REPLAY', 6: 'EXPIRED', 7: 'KEY', 8: 'INTERNAL'}
T = [1_800_000_000 * S]


class Host:
    """offset：這台主機的牆鐘與真實時間的差。"""

    def __init__(self, offset=0):
        self.offset = offset

    def now(self):
        return Time(nanoseconds=T[0] + self.offset, clock_type=ClockType.ROS_TIME)

    def shim(self):
        def sleep(sec):
            T[0] += int(sec * S)
        return types.SimpleNamespace(monotonic_ns=lambda: T[0] - 1_700_000_000 * S, sleep=sleep,
                                     time_ns=lambda: T[0] + self.offset, perf_counter_ns=lambda: T[0])


class Rec:
    topic_name = '/unused'

    def __init__(self):
        self.m = []

    def publish(self, m):
        self.m.append(copy.deepcopy(m))


def build(cls, module, host):
    module.time = host.shim()                       # 建構期間使用；之後每次呼叫前再設定
    sub = type(cls.__name__, (cls,), {'get_clock': lambda self: host})
    # rclpy 內部建構 timer 時需要真正的 clock
    sub.create_timer = lambda self, *a, **k: None
    n = sub()
    n.host = host
    return n


def save(v):
    v.n._save_clock_state()
    if getattr(v.n, '_clock_writer', None):               # 91b753e 起在背景執行緒寫檔
        v.n._clock_writer.join()


class Signer:
    def __init__(self, host):
        self.h, self.n = host, build(sn.SignerNode, sn, host)
        self.n._publisher = Rec()

    def sign(self, x=1.0, raw_stamp=None):
        """raw_stamp：commander 主機寫入的 DDS 來源時間；預設與 signer 同一時鐘。"""
        sn.time = self.h.shim()
        self.n._raw_stamp_ns = T[0] + self.h.offset if raw_stamp is None else raw_stamp
        t = Twist()
        t.linear.x = float(x)
        k = len(self.n._publisher.m)
        self.n._on_raw_twist(t)
        return self.n._publisher.m[-1] if len(self.n._publisher.m) > k else None


class Verifier:
    def __init__(self, host):
        self.h, self.n = host, build(vn.VerifierNode, vn, host)
        self.n._event_publisher, self.n._verified_publisher = Rec(), Rec()

    def feed(self, m):
        if m is None:
            return 'NOT_SIGNED'
        vn.time = self.h.shim()
        self.n._on_signed_twist(m)
        return CODE[self.n._event_publisher.m[-1].result_code]

    def tick(self):
        vn.time = self.h.shim()
        if hasattr(self.n, '_check_clock_step'):
            self.n._check_clock_step(self.h.now().nanoseconds)

    def got(self):
        return [m.linear.x for m in self.n._verified_publisher.m]


def adv(sec):
    T[0] += int(sec * S)


def recover(sig, ver, limit, step=1.0):
    """每 step 秒送一筆新命令，回傳第一次被接受前經過的秒數。"""
    t, last = T[0], ''
    while T[0] - t < limit * S:
        last = ver.feed(sig.sign())
        if last == 'OK':
            return f'{(T[0] - t) / S:.0f} s 後恢復'
        adv(step)
        ver.tick()
    return f'{limit} s 內未恢復（最後為 {last}）'


def case(name, text):
    print(f'{name:4} {text}', flush=True)


rclpy.init(args=['--ros-args', '-p', f'trust_store_path:={KEYS}/trust/trust_store.yaml', '-p',
                 f'private_key_path:={KEYS}/signer/mldsa44_private.key', '--log-level', 'fatal'])


def main():
    print('-- 原問題是否修好')
    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(1)
    for _ in range(300):
        v.feed(s.sign())
        adv(.01)
    s = Signer(h)
    case('G1', f'P1-02 只重啟 signer：{recover(s, v, 60)}')
    old = s.sign(9)
    v.feed(old)
    s, v = Signer(h), Verifier(h)
    adv(.01)
    case('G2', f'P1-07/08 兩端重啟後重放舊命令：{v.feed(old)}；新命令 {v.feed(s.sign())}')
    go, adv_ = s.sign(1), adv(.05)
    stop = s.sign(0)
    case('G3', f'P1-05 STOP 後放行舊 GO：{v.feed(stop)}, {v.feed(go)}；輸出 {v.got()}')
    m = s.sign()
    adv(5)
    a = v.feed(m)
    h.offset -= 5 * S
    case('G4', f'P1-03 過期後倒退 5 s 再送：{a} -> {v.feed(m)}')
    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(1)
    case('G5', 'P1-22 NaN/Inf 拒簽：' + str([s.sign(x) is None for x in (math.nan, math.inf, -math.inf)]))
    m = s.sign()
    seen = []
    for f in ('linear.x', 'linear.y', 'linear.z', 'angular.x', 'angular.y', 'angular.z'):
        c = copy.deepcopy(m)
        p, q = f.split('.')
        setattr(getattr(c.command, p), q, math.nan)
        seen.append(v.feed(c))
    case('G5', f'verifier 對六個欄位的 NaN：{seen}')

    print('-- 嘗試繞過或造成停擺')
    hs, hv = Host(3600 * S), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    m = s.sign(7)
    a = v.feed(m)
    adv(3600)
    case('X1', f'signer 快 1 小時：立即送達 {a}；1 小時後重送同一筆 {v.feed(m)}；輸出 {v.got()}')

    hs, hv = Host(80 * MS), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    v.feed(s.sign(0))
    m = s.sign(7)                                        # 扣留
    hv.offset -= 60 * S
    v.tick()
    a = v.feed(m)
    adv(60)
    v.tick()
    case('X2', f'signer 快 80 ms，verifier 倒退 60 s，扣留的命令：立即 {a}；60 s 後 {v.feed(m)}；輸出 {v.got()}')

    hs, hv = Host(0), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    v.feed(s.sign())
    hs.offset = 3600 * S
    adv(1)
    a = v.feed(s.sign())
    hs.offset = 0
    adv(1)
    b = v.feed(s.sign())
    s2 = Signer(hs)
    case('X3', f'signer 時鐘曾快 1 小時後校正：期間 {a}，校正後 {b}；之後只重啟 signer：{recover(s2, v, 7200, 10)}')

    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(1)
    v.feed(s.sign())
    h.offset = 3600 * S
    adv(1)
    a = v.feed(s.sign())
    h.offset = 0
    adv(1)
    b = v.feed(s.sign())
    v = Verifier(h)
    adv(.2)
    c = v.feed(s.sign())
    s = Signer(h)
    case('X4', f'同機時鐘曾快 1 小時後校正：期間 {a}，校正後 {b}；依文件重啟 verifier {c}；之後重啟 signer：{recover(s, v, 7200, 10)}')

    hs, hv = Host(), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    v.feed(s.sign())
    hv.offset = 3600 * S
    v.tick()
    adv(1)
    hv.offset = 0
    v.tick()
    case('X5', f'只有 verifier 時鐘曾快 1 小時（1 秒），現已正確：{recover(s, v, 7200, 10)}')

    for d in (-400, -600, -3000):
        s = Signer(Host())
        v = Verifier(Host())
        adv(1)
        case('X6', f'commander 主機時鐘 {d} ms，命令無延遲：{v.feed(s.sign(raw_stamp=T[0] + d * MS))}')
    s = Signer(Host())
    v = Verifier(Host())
    adv(1)
    raw = T[0] + 60 * S
    adv(50)
    case('X7', f'commander 快 60 s，raw 已延遲 50 s：{v.feed(s.sign(raw_stamp=raw))}')

    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(1)
    rec = []
    for i in range(20):
        rec.append((T[0], s.sign(i)))
        v.feed(rec[-1][1])
        adv(.05)
    adv(600)
    back = T[0] - rec[0][0] + S
    h.offset = -back                                     # verifier 停機期間時鐘倒退到錄製之前
    v = Verifier(h)
    burst = [v.feed(m) for _, m in rec]
    v = Verifier(h)
    res = []
    for t, m in rec:
        T[0] = max(T[0], t + back)
        res.append(v.feed(m))
    case('X8', f'verifier 停機期間倒退：一次全部重放 {burst.count("OK")}/20 通過；依原節奏重放 {res.count("OK")}/20 通過')

    hs, hv = Host(99 * MS), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    v.feed(s.sign())
    adv(.01)
    m = s.sign()
    adv(.69)
    hv.offset = -99 * MS
    v.tick()
    case('X9', f'signer 快 99 ms、verifier 倒退 99 ms（未達門檻），延遲 690 ms：{v.feed(m)}')

    s, v = Signer(Host()), Verifier(Host())
    adv(1)
    t = T[0]
    stop = s.sign(0, raw_stamp=t - 600 * MS)
    case('X10', f'signer 停頓 600 ms 後處理的最後一筆 STOP：{v.feed(stop)}；輸出 {v.got()}')

    if hasattr(Verifier(Host()).n, '_save_clock_state'):       # 只有修正後版本有狀態檔
        import os
        from rclpy.parameter import Parameter
        path = '/tmp/clock_state'
        decl = vn.VerifierNode.declare_parameter

        def declare(self, name, value=None, *r, **k):
            return decl(self, name, path if name == 'clock_state_path' else value, *r, **k)
        vn.VerifierNode.declare_parameter = declare
        h = Host()
        s, v = Signer(h), Verifier(h)
        adv(1)
        save(v)
        adv(.9)
        m = s.sign(7)
        a = v.feed(m)
        h.offset = -1 * S + 50 * MS                             # 停機期間倒退，仍晚於上次存檔
        adv(.01)
        v = Verifier(h)
        adv(.4)
        case('X11', f'狀態檔：存檔後 0.9 s 執行的命令 {a}，停機期間倒退 0.95 s，重啟後重放 {v.feed(m)}')
        os.unlink(path)
        h = Host()
        s, v = Signer(h), Verifier(h)
        adv(1)
        h.offset = 3600 * S
        v.tick()
        save(v)
        h.offset = 0
        v = Verifier(h)
        adv(.2)
        case('X12', f'狀態檔：時鐘曾快 1 小時並存檔，校正後重啟 verifier：{recover(s, v, 7200, 10)}')


if __name__ == '__main__':
    main()
