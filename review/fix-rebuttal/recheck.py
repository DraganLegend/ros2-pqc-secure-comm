#!/usr/bin/env python3
"""複驗 c965a7e：針對新修正的攻擊，以及被拒絕採用的兩個替代方案各會放行什麼。用法：recheck.py <keys_dir>"""
import logic
from logic import MS, S, T, Host, Signer, Verifier, adv, case, recover, vn

print('-- X1、X2 新修正的邊界')
for skew in (1, 50, 99, 100):
    hs, hv = Host(skew * MS), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    v.feed(s.sign(0))
    m = s.sign(7)
    r = []
    for step in (0.101, 0.5, 60):
        w = Verifier(hv)
        hv.offset = 0
        adv(.3)
        w.feed(s.sign(0))
        m = s.sign(7)
        hv.offset = -int(step * S)
        w.tick()
        adv(max(0, step - .1))
        for _ in range(12):                                 # 時鐘追上前後都試
            c = w.feed(m)
            r.append(c)
            adv(.05)
        hv.offset = 0
    case('Y1', f'signer 快 {skew} ms，三種倒退量、各 12 個時點放行扣留命令：OK {r.count("OK")}/{len(r)}')

hs, hv = Host(3600 * S), Host()
s, v = Signer(hs), Verifier(hv)
adv(1)
ms = []
for i in range(5):
    ms.append(s.sign(i))
    adv(.1)
a = [v.feed(m) for m in (ms[2], ms[4])]
adv(3600 - .5)
case('Y2', f'signer 快 1 小時，verifier 只看過第 3、5 筆 {a}；時間到後重送五筆 {[v.feed(m) for m in ms]}')
hs.offset = 0
adv(1)
case('Y2', f'  校正 signer、不重啟：{v.feed(s.sign())}')

print('-- X1 修正的副作用')


def slow_boot():
    """整台機器重開後時鐘慢 1 小時；攻擊者只有重開前錄到的一筆命令。"""
    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(1)
    m = s.sign(9)
    v.feed(m)
    adv(5)
    h.offset = -3600 * S
    s, v = Signer(h), Verifier(h)
    adv(.2)
    return h, s, v, m


h, s, v, m = slow_boot()
a = v.feed(s.sign())
b = v.feed(m)
case('Y3', f'開機時鐘慢 1 小時：正常命令 {a}；重送一筆舊命令 {b}；之後正常命令：{recover(s, v, 7200, 10)}')
h, s, v, m = slow_boot()
v.feed(m)
h.offset = 0
v.tick()
adv(.2)
case('Y3', f'  同上，但隨後完成對時：{v.feed(s.sign())}')

print('-- 依文件復原後，錄音能否復活')


def glitch(both):
    """同機時鐘快 1 小時，期間執行並被錄下一筆，之後校正。"""
    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(1)
    v.feed(s.sign(0))
    h.offset = 3600 * S
    adv(1)
    m, due = s.sign(9), T[0] + 3600 * S                    # 校正後的時鐘要到 due 才追上這筆的時間戳
    v.feed(m)
    h.offset = 0
    adv(1)
    v = Verifier(h)
    if both:
        s = Signer(h)
    adv(.2)
    a = v.feed(s.sign(0))
    T[0] = due - 50 * MS
    v.feed(s.sign(0))
    adv(.04)                                               # 正常命令間隔 50 ms，趁空檔重送
    return a, v.feed(m), v.got()[-1]


case('Y4', f'只重啟 verifier：正常命令 {(r := glitch(False))[0]}；1 小時後重送 {r[1]}，最後輸出 {r[2]}')
case('Y4', f'整機重開（兩端都重啟）：正常命令 {(r := glitch(True))[0]}；1 小時後重送 {r[1]}，最後輸出 {r[2]}')

print('-- 兩個未採用的替代方案')


class StampOrder(vn.VerifierNode):
    """替代 A：以 source_stamp 取代 sequence 判斷新舊。被拒的未來命令另外記住，不墊高門檻。"""

    def __init__(self):
        super().__init__()
        window, seen = self._replay_window, set()
        self._now = None

        class W:
            def check_and_update(w, src, key, seq):
                m = self._cur
                st = m.source_stamp.sec * S + m.source_stamp.nanosec
                if st - self.get_clock().now().nanoseconds > self._max_future_skew_ns:
                    seen.add(seq)
                    return False
                return seq not in seen and window.check_and_update(src, key, st)
        self._replay_window = W()

    def _on_signed_twist(self, msg):
        self._cur = msg
        super()._on_signed_twist(msg)


class Baseline(vn.VerifierNode):
    """替代 B：快轉後回到原偏移（容許 100 ms）視為校正，不設門檻。"""

    def _check_clock_step(self, now_ns):
        off = now_ns - self._monotonic_ns()
        if not hasattr(self, '_base'):
            self._base = self._clock_offset_ns
        if off > self._clock_offset_ns + self._max_future_skew_ns:
            self._base = self._clock_offset_ns
        if abs(off - self._base) <= self._max_future_skew_ns:
            self._clock_offset_ns = off
            return
        super()._check_clock_step(now_ns)


def with_class(cls, fn):
    old = vn.VerifierNode
    vn.VerifierNode = cls or old
    try:
        return fn()
    finally:
        vn.VerifierNode = old


def signer_glitch():
    """signer 曾快 1 小時並簽了一筆，被扣留；校正後正常運作（signer 沒有重啟）。"""
    hs, hv = Host(), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    v.feed(s.sign(0))
    hs.offset = 3600 * S
    adv(1)
    m = s.sign(9)
    hs.offset = 0
    adv(1)
    a = v.feed(s.sign(0))
    adv(3598.95)
    v.feed(s.sign(0))
    adv(.04)
    v.tick()
    return f'校正後 {a}；1 小時後放行扣留命令 {v.feed(m)}'


def signer_glitch_restart():
    hs, hv = Host(), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    hs.offset = 3600 * S
    v.feed(s.sign(0))
    hs.offset = 0
    adv(1)
    v.feed(s.sign(0))
    return recover(Signer(hs), v, 7200, 10)


def verifier_glitch():
    hs, hv = Host(), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    v.feed(s.sign(0))
    m = s.sign(9)
    hv.offset = 3600 * S
    v.tick()
    adv(1)
    hv.offset = 0
    v.tick()
    return f'{recover(s, v, 7200, 10)}；快轉前扣留的命令 {v.feed(m)}'


def wrong_baseline():
    """開機時鐘慢 1 小時 → 對時 → 又錯誤地倒退回開機時的偏移。commander/signer 在另一台、時鐘正確。"""
    hs, hv = Host(), Host(-3600 * S)
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    v.tick()
    hv.offset = 0
    adv(1)
    v.tick()
    v.feed(s.sign(0))
    adv(1)
    m = s.sign(9)
    adv(2)
    a = v.feed(m)
    hv.offset = -3600 * S
    v.tick()
    adv(3598)
    v.tick()
    return f'倒退前 {a}；1 小時後放行同一筆 {v.feed(m)}'


for label, cls in (('現行', None), ('替代 A', StampOrder)):
    case('Z1', f'{label}：signer 曾超前，{with_class(cls, signer_glitch)}')
    case('Z1', f'{label}：signer 曾超前後重啟，{with_class(cls, signer_glitch_restart)}')
for label, cls in (('現行', None), ('替代 B', Baseline)):
    case('Z2', f'{label}：verifier 曾快 1 小時，{with_class(cls, verifier_glitch)}')
    case('Z2', f'{label}：回到錯誤的舊偏移，{with_class(cls, wrong_baseline)}')
