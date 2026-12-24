#!/usr/bin/env python3
"""反駁 1ded93d：驗章後讀時鐘、max_ttl_ms、重放視窗改寫。用法：hardening.py <keys_dir>；9eae1b2 可作對照。"""
import itertools
import random
import time

from logic import MS, S, T, Host, Signer, Verifier, adv, case, recover
from ros2_pqc_crypto.replay_window import ReplayWindow


def pair(offset=0):
    h = Host(offset)
    s, v = Signer(h), Verifier(h)
    adv(1)
    v.feed(s.sign(0))
    adv(.05)
    return h, s, v


def during_verify(v, act):
    """在下一次驗章期間執行 act。"""
    real = v.n._backend.verify

    def verify(*a):
        v.n._backend.verify = real
        act()
        return real(*a)
    v.n._backend.verify = verify


print('-- 驗章後讀時鐘')
for ms in (400, 499, 501, 5000):
    h, s, v = pair()
    m = s.sign(9)
    during_verify(v, lambda: adv(ms / 1000))
    case('H1', f'驗章期間停頓 {ms} ms（ttl 500）：{v.feed(m)}；下一筆 {v.feed(s.sign())}')
h, s, v = pair()
m = s.sign(9)
adv(5)


def back():
    h.offset = -5 * S


during_verify(v, back)
case('H2', f'已過期 5 s 的命令，驗章期間時鐘倒退 5 s：{v.feed(m)}')
h, s, v = pair()
m = s.sign(9)
adv(5)
back()
bad = s.sign()
bad.signature[0] ^= 1
r = [v.feed(bad) for _ in range(3)]
case('H3', f'倒退 5 s 後先灌無效簽章 {set(r)}，再送過期命令：{v.feed(m)}')
h, s, v = pair()
h.offset = 3600 * S
bad = s.sign()
bad.signature[0] ^= 1
v.feed(bad)
adv(.1)
h.offset = 0
case('H3', f'快轉 1 小時約 0.1 s，期間只收到無效簽章，校正後：{recover(s, v, 7200, 5)}')


def stall_between_reads(v, sec):
    """now 與 monotonic 兩次讀取之間停頓。"""
    real = v.n._monotonic_ns

    def mono():
        v.n._monotonic_ns = real
        adv(sec)
        return real()
    v.n._monotonic_ns = mono


for sec in (.05, .09, 2):
    h, s, v = pair()
    adv(.2)
    m = s.sign(9)
    adv(.45)
    stall_between_reads(v, sec)
    a, r = v.feed(m), []
    for _ in range(6):
        r.append(v.feed(s.sign()))
        adv(.05)
    case('H4', f'age 450 ms，兩次讀取之間停頓 {sec * 1000:.0f} ms：{a}；之後每 50 ms 一筆 {r}')

print('-- max_ttl_ms')
for ttl in (500, 1000, 5000, 2**32 - 1):
    r = []
    for age in (.4, .99, 1.01, 4, 60):
        h, s, v = pair()
        s.n._ttl_ms = ttl
        m = s.sign(9)
        adv(age)
        r.append(f'{age}s={v.feed(m)}')
    case('M1', f'signer ttl_ms={ttl}：{" ".join(r)}')

print('-- 重放視窗：與定義逐筆比對')


def spec(w):
    seen = set()

    def f(q):
        ok = q not in seen and (not seen or q > max(seen) - w)
        if ok:
            seen.add(q)
        return ok
    return f


n = bad_n = 0
for w in range(1, 5):
    for seq in itertools.product(range(7), repeat=6):
        x, y = ReplayWindow(w), spec(w)
        for q in seq:
            n += 1
            bad_n += x.check_and_update('s', 'k', q) != y(q)
case('W1', f'窮舉 window 1 至 4、值 0 至 6、長度 6：{n} 次判定，不一致 {bad_n}')
rnd = random.Random(1)
n = bad_n = 0
for w in (1, 2, 3, 7, 64, 1000):
    for base in (0, T[0], 2**64 - 5000):
        for _ in range(8):
            x, y, top = ReplayWindow(w), spec(w), base
            for _ in range(400):
                top = min(2**64 - 1, top + rnd.choice((0, 0, 1, 1, 2, w - 1, w, w + 1, 3 * w)))
                q = min(2**64 - 1, max(0, top - rnd.randrange(0, 2 * w + 2)))
                n += 1
                bad_n += x.check_and_update('s', 'k', q) != y(q)
case('W2', f'隨機，含 ns 級與接近 2**64 的值：{n} 次判定，不一致 {bad_n}')
for w in (1, 64, 100000):
    x = ReplayWindow(w)
    for q in range(min(w, 20000)):
        x.check_and_update('s', 'k', q)
    t = time.perf_counter()
    for q in range(200):
        x.check_and_update('s', 'k', 200000 + q)
        x.check_and_update('s', 'k', q)
    case('W3', f'window={w}：每次判定約 {(time.perf_counter() - t) / 400 * 1e6:.1f} us')
print(end='', flush=True)
