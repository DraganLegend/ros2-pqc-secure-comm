"""用法：stats.py <1ded93d 的 A/B raw> <run.sh 的輸出目錄>"""
import sys, itertools, random, numpy as np
from pathlib import Path
R, O = Path(sys.argv[1]), Path(sys.argv[2])
def ci(d, t): return f'{d.mean():+.4f} ± {t*d.std(ddof=1)/len(d)**.5:.4f}'
SEG = {'整段（callback 開始到發布）': ('callback_begin', 'publish_begin'), ' 進入到查金鑰': ('callback_begin', 'key_begin'), ' 查金鑰': ('key_begin', 'key_end'),
       ' 編碼': ('encode_begin', 'encode_end'), ' 驗章': ('verify_begin', 'verify_end'), ' 驗章後到發布': ('verify_end', 'publish_begin')}
print('一、對方 A/B 原始檔，計時開啟：驗證段拆開，每輪 p50 的差 B−A（ms，6 輪，95%）')
P = {}
for f in R.glob('*_on.*.npz'):
    n, r, c, _ = f.name.split('.'); d = np.load(f); k = d['verifier_tag'] >= 100; P[n[0], int(r), int(c)] = {s: (d['verifier_' + b] - d['verifier_' + a])[k] / 1e6 for s, (a, b) in SEG.items()}
for s in SEG:
    m = np.array([[np.median(np.concatenate([P[v, r, c][s] for c in range(5)])) for r in range(6)] for v in 'AB']); d = m[1] - m[0]
    print(f'  {s:18s} A {m[0].mean():.4f} B {m[1].mean():.4f} 差 {ci(d, 2.571)} 同向 {max((d>0).sum(), (d<0).sum())}/6')
print('\n二、對方 A/B，計時關閉 p99：不同檢定')
S = {}
for f in R.glob('*_off.*.npz'):
    n, r, c, _ = f.name.split('.'); d = np.load(f); S[n[0], int(r), int(c)] = (d['runner_verified'] - d['runner_sent0'])[100:] / 1e6
D = lambda q, cs: np.array([np.percentile(np.concatenate([S['B', r, c] for c in cs]), q) - np.percentile(np.concatenate([S['A', r, c] for c in cs]), q) for r in range(6)])
d = D(99, range(5)); print('  每輪差', d.round(3), ci(d, 2.571), 't =', (d.mean() / (d.std(ddof=1) / 6**.5)).round(2), '（雙尾 5% 門檻 2.571）；6 輪至少 5 輪同向的機率（無差異時）', 14 / 64)
e = np.array([np.percentile(S['B', r, c], 99) - np.percentile(S['A', r, c], 99) for r in range(6) for c in range(5)]); print('  逐段（30 對，各 2,000 筆）', ci(e, 2.045), f'變大 {(e > 0).sum()}/30')
for q in (50, 95): e = np.array([np.percentile(S['B', r, c], q) - np.percentile(S['A', r, c], q) for r in range(6) for c in range(5)]); print(f'  逐段 p{q}', ci(e, 2.045), f'變大 {(e > 0).sum()}/30')

print('\n三、同一行程內隨機輪流執行四種 callback（計時開啟，其餘元件都是 1ded93d）')
pick = np.array(random.Random(20261224).choices(range(4), k=200000)); N = ['A 8a226d5', 'C c965a7e', 'B 1ded93d', 'B 但只讀一次時鐘']; M = {s: [] for s in SEG}; bad = lost = tot = 0; n99 = []; lat = []
for f in sorted((O / 'mix').glob('*.npz')):
    d = np.load(f); bad += (d['runner_events'][:, 2] != 0).sum(); lost += (d['runner_verified'] == 0).sum(); tot += len(d['runner_sent0']); t = d['verifier_tag'].astype(int); a = np.where(t >= 100, pick[t], -1)
    for s, (b, e) in SEG.items(): x = (d['verifier_' + e] - d['verifier_' + b]) / 1e6; M[s].append([np.median(x[a == i]) for i in range(4)])
    x = (d['verifier_publish_begin'] - d['verifier_callback_begin']) / 1e6; n99.append([np.percentile(x[a == i], 99) for i in range(4)])
    y = (d['runner_verified'] - d['runner_sent0'])[t] / 1e6; lat.append([np.percentile(y[a == i], (50, 99)) for i in range(4)])
print(f'  {len(n99)} 次啟動，共 {tot} 筆，遺失 {lost}，非 OK {bad}')
for s in SEG:
    m = np.array(M[s]); print(f'  {s:18s} p50 ' + ' '.join(f'{v:.4f}' for v in m.mean(0)) + f' | C−A {ci(m[:,1]-m[:,0], 2.776)} | B−C {ci(m[:,2]-m[:,1], 2.776)} | B−A {ci(m[:,2]-m[:,0], 2.776)} | B−B只讀一次 {ci(m[:,2]-m[:,3], 2.776)}')
m = np.array(n99); print('  整段 p99', m.mean(0).round(4), 'B−A', ci(m[:, 2] - m[:, 0], 2.776)); m = np.array(lat)
for j, q in enumerate(('p50', 'p99')): print(f'  端到端 {q}', m[:, :, j].mean(0).round(3), 'B−A', ci(m[:, 2, j] - m[:, 0, j], 2.776), 'B−C', ci(m[:, 2, j] - m[:, 1, j], 2.776))
print('  條件順序：', '、'.join(N))

print('\n四、冷啟動'); C = {}
for f in (O / 'cold').glob('*.npz'):
    v, i, _ = f.name.split('.'); d = np.load(f); g, s = d['runner_verified'], d['runner_sent0']; l = g == 0; k = l.sum()
    C[v, int(i)] = (k, l[:k].all(), (d['runner_events'][:, 2] != 0).sum(), (d['ready_signer'] - s[0]) / 1e6, (d['ready_verifier'] - s[0]) / 1e6, int(d['meta_sigkill']))
n = max(i for _, i in C) + 1; L = {v: np.array([C[v, i] for i in range(n)], float) for v in ('A', 'C', 'B', 'B_nowait')}
for v, a in L.items(): print(f'  {v:9s} {n} 次 遺失平均 {a[:,0].mean():.2f} 中位 {np.median(a[:,0]):.0f} 最多 {a[:,0].max():.0f} 開頭連續 {a[:,1].sum():.0f} 非OK {a[:,2].sum():.0f} SIGKILL {a[:,5].sum():.0f} | 就緒中位 ms signer {np.median(a[:,3]):.1f} verifier {np.median(a[:,4]):.1f}；verifier 較晚 {(a[:,4]>a[:,3]).mean():.2f}')
for x, y in (('A', 'B'), ('A', 'C'), ('C', 'B'), ('B_nowait', 'B'), ('A', 'B_nowait')): print(f'  {y} − {x}：遺失 {ci(L[y][:,0]-L[x][:,0], 1.976)} 筆；verifier 就緒 {ci(L[y][:,4]-L[x][:,4], 1.976)} ms；signer 就緒 {ci(L[y][:,3]-L[x][:,3], 1.976)} ms')
a = L['B_nowait']; w = np.maximum(a[:, 3], a[:, 4] + 100) - np.maximum(a[:, 3], a[:, 4]); print(f'  依 B_nowait 就緒時間，多等 100 ms 讓兩端就緒平均延後 {w.mean():.1f} ms')
