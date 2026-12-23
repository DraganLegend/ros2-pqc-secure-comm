"""用法：recompute.py <ab-8a226d5-c965a7e/raw>。不使用對方分析程式，由原始檔重算 A/B。"""
import sys, itertools, numpy as np
from pathlib import Path
R = Path(sys.argv[1]); T6 = 2.5706; Q = {'p50': 50, 'p95': 95, 'p99': 99, 'max': 100}
def ci(d): return d.mean(), T6 * d.std(ddof=1) / len(d)**.5, d.std(ddof=1)
def judge(a, b):
    d = b - a; m, h, s = ci(d); v = max(a.std(ddof=1), b.std(ddof=1))
    p = np.mean([abs((d * np.array(g)).mean()) >= abs(m) - 1e-12 for g in itertools.product((1, -1), repeat=6)])
    return f'{m:+.4f} [{m-h:+.4f}, {m+h:+.4f}] 差值SD {s:.4f} 版本輪次SD {v:.4f} 新={"PROVEN" if abs(m)>max(h,s) else "NOT PROVEN"} 舊={"PROVEN" if abs(m)>max(h,v) else "NOT PROVEN"} 輪次同向 {max((d>0).sum(),(d<0).sum())}/6 符號翻轉 p={p:.3f}'
S, F, began = {}, {}, []
for f in sorted(R.glob('*_o*.npz')):
    n, r, c, _ = f.name.split('.'); d = np.load(f); g, s = d['runner_verified'], d['runner_sent0']
    assert len(s) == 2100; e = d['runner_events']
    F.setdefault(n, []).append([(g == 0).sum(), (e[:, 2] != 0).sum(), len(s) - len(e), d['runner_duplicates'].sum(), not d['meta_ready'], int(d['meta_sigkill'])])
    S[n, int(r), int(c)] = (g - s)[100:] / 1e6; began.append((float(d['meta_began']), f.name[:-4]))
print('檔數', len(S)); [print(n, '遺失/非OK/缺事件/重複/未就緒/SIGKILL', np.sum(v, 0)) for n, v in F.items()]
M = {n: np.array([[np.percentile(np.concatenate([S[n, r, c] for c in range(5)]), q) for q in Q.values()] for r in range(6)]) for n in F}
for n, m in M.items(): print(n, *(f'{q}: ' + ' '.join(f'{x:.3f}' for x in m[:, i]) + f' | SD {m[:, i].std(ddof=1):.3f}' for i, q in enumerate(Q)), sep='\n  ')
for s in ('off', 'on'):
    for i, q in enumerate(Q): print(s, q, judge(M['A_' + s][:, i], M['B_' + s][:, i]))
print('關與開合併（各輪兩個差值平均）', *(f'{q} ' + judge((M['A_off'] + M['A_on'])[:, i] / 2, (M['B_off'] + M['B_on'])[:, i] / 2) for i, q in enumerate(Q)), sep='\n  ')
o = [n for _, n in sorted(began)]; print('執行順序（前 24 段）', o[:24]); print('每對先後 A 先', sum(o[i][0] == 'A' for i in range(0, 120, 2)), 'B 先', sum(o[i][0] == 'B' for i in range(0, 120, 2)), '相鄰必為同輪同段', all(o[i][1:] == o[i + 1][1:] for i in range(0, 120, 2)))
print('\n每秒檢查：B 的計時器每 1 秒觸發，100 Hz 下固定落在相同的 (編號 mod 100)。每段折疊後取各相位的中位數，再取最高相位減整體中位數（ms）')
for n in F:
    x = np.array([np.median(S[k].reshape(20, 100), 0) for k in S if k[0] == n]); y = x - np.median(x, 1, keepdims=True); print(' ', n, '最高相位平均', y.max(1).mean().round(3), '標準誤', (y.max(1).std(ddof=1) / 30**.5).round(3))
print('\n冷啟動'); C = {}
for f in sorted(R.glob('*_cold.*.npz')):
    v, r, _ = f.name.split('.'); d = np.load(f); g, s = d['runner_verified'], d['runner_sent0']; l = (g == 0); k = l.sum(1)
    assert all(l[i, :k[i]].all() for i in range(len(k))); C.setdefault(v[0], []).append(k)
A, B = (np.array(C[v]) for v in 'AB'); print('每輪遺失', A.sum(1), B.sum(1)); print('遺失筆數', judge(A.sum(1).astype(float), B.sum(1).astype(float)))
d = B - A; print('全部遺失都是開頭連續；每次啟動平均', A.mean().round(2), B.mean().round(2), '中位', np.median(A), np.median(B), '最多', A.max(), B.max(), '相鄰配對差平均', d.mean().round(2), '±', (1.96 * d.std(ddof=1) / d.size**.5).round(2))
print('遺失筆數分布 0..24  A', np.bincount(A.ravel(), minlength=25), '\n                  B', np.bincount(B.ravel(), minlength=25))
