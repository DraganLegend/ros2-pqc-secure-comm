"""以對方未修改的 analyze_ab.py 測裁決規則。用法：ab_rule.py <對方 phase3-latency 目錄> <raw 目錄>
合成資料只用來測分析程式，不是量測。"""
import contextlib, io, sys, tempfile, numpy as np
from pathlib import Path
sys.path.insert(0, sys.argv[1]); import analyze_ab as ab
raw = sys.argv[2]
def case(label, change):
    t = Path(tempfile.mkdtemp())
    for b in range(5):
        d = dict(np.load(f'{raw}/ovh_off.{b}.npz')); np.savez(t / f'A_off.{b}.0.npz', **d)
        e = {k: v.copy() for k, v in d.items()}; change(e, b); np.savez(t / f'B_off.{b}.0.npz', **e)
    runs = ab.load(t, False); o = io.StringIO()
    with contextlib.redirect_stdout(o): rows = ab.table(runs); ab.compare(runs, rows, {})
    print(f'--- {label}'); [print(l) for l in o.getvalue().split('\n') if l.startswith('off ') and ' max' not in l and 'p99.9' not in l]
def shift(ms):
    def f(e, b): e['runner_verified'][e['runner_verified'] > 0] += int(ms * 1e6)
    return f
def drop(q):
    def f(e, b):
        x = e['runner_verified'] - e['runner_sent0']; e['runner_verified'][x > np.quantile(x, 1 - q)] = 0
    return f
for ms in (.3, .5, .6): case(f'B = A 每筆精確加 {ms} ms（5 輪方向、大小完全一致）', shift(ms))
for q in (.05, .30): case(f'B = A 但遺失最慢的 {q:.0%}（實際沒有任何一筆變快）', drop(q))
R = np.random.default_rng(20261224)
print('--- 模擬：6 輪，輪次間漂移 SD=0.5 ms 兩版共用，配對後殘差 SD 每版 0.08；判為 PROVEN 的比例')
for eff in (0, .1, .2, .3, .5, .7):
    c = p = 0
    for _ in range(4000):
        dr = R.normal(0, .5, 6); a = 2.5 + dr + R.normal(0, .08, 6); b = 2.5 + dr + eff + R.normal(0, .08, 6)
        c += ab.verdict(a, b)[3] == "PROVEN"; d = b - a; p += abs(d.mean()) > 2.571 * d.std(ddof=1) / 6**.5
    print(f'真實差 {eff} ms：現行規則 {c / 4000:.3f}；只看配對 95% 區間 {p / 4000:.3f}')
