"""用法：aa_stats.py <aa 目錄> <cold 目錄>。A/A 誤判率、已知 0.3 ms 的檢出、可偵測差異、計時負擔、冷啟動。"""
import sys, itertools, numpy as np
from pathlib import Path
A, C = map(Path, sys.argv[1:3]); T = {5: 2.776, 6: 2.571}
X, cpu = {}, {}
for f in sorted(A.glob('*.npz')):
    n, r, c, _ = f.name.split('.'); d = np.load(f)
    g = d['runner_verified'].astype(float); X[n, int(r), int(c)] = np.where(g > 0, g - d['runner_sent0'], np.nan)[100:] / 1e6
st = {'p50': 50, 'p95': 95, 'p99': 99, 'p99.9': 99.9, 'max': 100}
def rnd(n, r, ch=range(5)): return np.array([np.percentile(np.concatenate([X[n, r, c] for c in ch]), q) for q in st.values()])
M = {n: np.array([rnd(n, r) for r in range(6)]) for n in ('A_off', 'B_off', 'C_off', 'A_on')}
print('遺失', {n: int(sum(np.isnan(v).sum() for k, v in X.items() if k[0] == n)) for n in M})
for n, m in M.items():
    print(n); [print('  輪', r, np.round(v, 3)) for r, v in enumerate(m)]; print('  輪次間 SD', np.round(m.std(0, ddof=1), 3))
def rule(a, b):
    d = b - a; k = len(d); h = T[k] * d.std(ddof=1) / k**.5; ci = abs(d.mean()) > h
    return d.mean(), h, d.std(ddof=1), max(a.std(ddof=1), b.std(ddof=1)), ci and abs(d.mean()) > max(a.std(ddof=1), b.std(ddof=1)), ci and abs(d.mean()) > d.std(ddof=1)
print('\n比較 統計量 平均差 ±95% 差值SD 版本輪次SD | 舊規則 新規則')
for lab, a, b in [('A/A B-A', 'A_off', 'B_off'), ('+0.3ms C-A', 'A_off', 'C_off'), ('+0.3ms C-B', 'B_off', 'C_off'), ('計時開-關', 'A_off', 'A_on')]:
    for i, s in enumerate(st):
        m, h, sd, sv, o, n = rule(M[a][:, i], M[b][:, i]); print(f'{lab:10s} {s:5s} {m:+.3f} ±{h:.3f} {sd:.3f} {sv:.3f} | {"PROVEN" if o else "NOT PROVEN":10s} {"PROVEN" if n else "NOT PROVEN"}')
# 可偵測差異與誤判率：把真實 A/A 的每輪差值隨機翻轉正負號（虛無假設），並以 A/A 量到的 SD 做常態模擬
R = np.random.default_rng(1); print('\nA/A 差值全部 64 種正負翻轉下的誤判率 | 以量到的漂移與殘差模擬 20,000 次：誤判率、八成檢出所需差異（ms）')
for i, s in enumerate(st):
    a, b = M['A_off'][:, i], M['B_off'][:, i]; d = b - a; mid = (a + b) / 2; fo = fn = 0
    for sg in itertools.product((-1, 1), repeat=6):
        e = d * np.array(sg) / 2; x = rule(mid - e, mid + e); fo += x[4]; fn += x[5]
    sd = d.std(ddof=1); drift = max(mid.var(ddof=1) - sd**2 / 4, 0)**.5; N = 20000
    base = R.normal(0, drift, (N, 6)); ea, eb = R.normal(0, sd / 2**.5, (2, N, 6))
    def rate(eff):
        a_, b_ = base + ea, base + eb + eff; dd = b_ - a_; mean = abs(dd.mean(1)); sdd = dd.std(1, ddof=1); ci = mean > T[6] * sdd / 6**.5
        return (ci & (mean > np.maximum(a_.std(1, ddof=1), b_.std(1, ddof=1)))).mean(), (ci & (mean > sdd)).mean()
    need = []
    for k in (0, 1):
        lo, hi = 0, 50
        for _ in range(30):
            q = (lo + hi) / 2
            if rate(q)[k] < .8: lo = q
            else: hi = q
        need.append(hi)
    print(f'{s:5s} 舊 {fo}/64 新 {fn}/64 | 誤判 舊 {rate(0)[0]:.4f} 新 {rate(0)[1]:.4f} | 八成檢出 舊 {need[0]:.3f} 新 {need[1]:.3f} | 漂移SD {drift:.3f} 差值SD {sd:.3f}')
def fam(k):
    n = 0
    for sg in itertools.product((-1, 1), repeat=6):
        hit = 0
        for i in range(5):
            a, b = M['A_off'][:, i], M['B_off'][:, i]; e = (b - a) * np.array(sg) / 2; hit |= rule((a + b) / 2 - e, (a + b) / 2 + e)[k]
        n += hit
    return n
print('五個統計量至少一個誤判（64 種翻轉）：舊', fam(4), '新', fam(5))
pc = [np.nanpercentile(X[k], 50) - np.nanpercentile(X['A_off', k[1], k[2]], 50) for k in X if k[0] == 'B_off']; print('單段 p50 的 A/A 差 SD', round(float(np.std(pc, ddof=1)), 3))
print('\n冷啟動（每次 30 筆、各 50 次）：條件 >10ms啟動 遺失筆數 有遺失啟動 最大ms 受阻啟動最大延遲中位')
for n in ('hz100', 'hz20', 'hz100_d100', 'ack200_d100'):
    mx = []; lost = []
    for f in C.glob(f'{n}.*.npz'):
        d = np.load(f); g = d['runner_verified'].astype(float); x = np.where(g > 0, (g - d['runner_sent0']) / 1e6, np.nan); mx.append(np.nanmax(x) if (g > 0).any() else np.nan); lost.append(int((g == 0).sum()))
    mx = np.array(mx); t = mx[mx > 10]; print(n, f'{len(t)}/{len(mx)}', sum(lost), f'{sum(l > 0 for l in lost)}', f'每次遺失中位 {np.median(lost):.0f} 最多 {max(lost)}', round(float(np.nanmax(mx)), 1), round(float(np.median(t)), 1) if len(t) else None)
