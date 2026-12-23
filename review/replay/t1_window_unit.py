"""T1：直接測產品的 ReplayWindow。含邊界、極值，以及與獨立參考模型的隨機比對。"""
import random, time
from ros2_pqc_crypto.replay_window import ReplayWindow
from common import Report, U64
r = Report()
w = ReplayWindow(64)
seqs = [100, 163, 100, 99, 101, 101, 164, 100, 102]
r.check(f'W=64 依序 {seqs}', [w.check_and_update('s', 'k', q) for q in seqs],
        [True, True, False, False, True, False, True, False, True])
w = ReplayWindow(1)
r.check('W=1 依序 [5,4,5,6,8,7]', [w.check_and_update('s', 'k', q) for q in [5, 4, 5, 6, 8, 7]],
        [True, False, False, True, True, False])
w = ReplayWindow(64)
r.check('首筆即 2^64-1，之後 0,1,2^63,2^64-64,2^64-63',
        [w.check_and_update('s', 'k', q) for q in [U64, 0, 1, 2**63, U64 - 64, U64 - 63]],
        [True, False, False, False, False, True])
rng, bad, n = random.Random(20261223), 0, 0
for W in (1, 2, 3, 64):
    for _ in range(400):
        w, seen, hi, cur = ReplayWindow(W), set(), None, rng.choice([0, 50, 2**63, U64 - 300])
        for _ in range(200):
            q = min(U64, max(0, cur + rng.randint(-W - 3, 3)))
            want = q not in seen and (hi is None or q > hi - W)   # 參考模型：記住全部歷史
            got = w.check_and_update('s', 'k', q)
            n += 1; bad += got != want
            if want: seen.add(q); hi = q if hi is None else max(hi, q)
            cur = max(cur, q)
r.check(f'隨機比對 {n} 次，與參考模型不一致次數', bad, 0)
w = ReplayWindow(64)
for q in range(100000): w.check_and_update('s', 'k', q)
r.check('10 萬筆後 accepted_sequences 大小', len(w._states[('s', 'k')].accepted_sequences), 64)
for W in (64, 4096, 65536):
    w = ReplayWindow(W)
    for q in range(W): w._states.setdefault(('s','k'), __import__('ros2_pqc_crypto.replay_window', fromlist=['x']).ReplayState()).accepted_sequences.add(q)
    w._states[('s','k')].highest_sequence_seen = W - 1
    t = time.perf_counter()
    for q in range(W, W + 50): w.check_and_update('s', 'k', q)
    print(f'INFO | 滿載視窗 W={W} 每筆 check_and_update 平均 {(time.perf_counter()-t)/50*1e6:.1f} us')
r.done()
