"""用法：stats.py <run.sh 的輸出目錄>"""
import sys, numpy as np
from pathlib import Path
O = Path(sys.argv[1]); C = {}
for f in sorted((O / 'cold').glob('*.npz')):
    v, i, _ = f.name.split('.'); d = np.load(f); g, s = d['runner_verified'], d['runner_sent0']; l = g == 0; k = int(l.sum())
    x = (g - s)[~l] / 1e6
    C[v, int(i)] = (k, bool(l[:k].all()), int((d['runner_events'][:, 2] != 0).sum()), (d['ready_signer'] - s[0]) / 1e6, (d['ready_verifier'] - s[0]) / 1e6, (g[~l].min() - s[0]) / 1e6, int((x > 10).sum()), x.max(), int(d['meta_sigkill']))
N = max(i for _, i in C) + 1; arms = ['A', 'A_wait', 'B_nowait', 'B', 'B_wait200']
L = {v: np.array([C[v, i] for i in range(N)], float) for v in arms}
print(f'冷啟動，各 {N} 次；時間為相對於第 0 筆送出的 ms\n條件 遺失平均 中位 最多 開頭連續 非OK SIGKILL | signer就緒中位 verifier就緒中位 verifier較晚的比例 | 首筆送達中位 >10ms筆數')
for v, a in L.items(): print(f'{v:10s} {a[:,0].mean():6.2f} {np.median(a[:,0]):4.0f} {a[:,0].max():4.0f} {a[:,1].sum():4.0f}/{N} {a[:,2].sum():3.0f} {a[:,8].sum():2.0f} | {np.median(a[:,3]):6.1f} {np.median(a[:,4]):6.1f} {(a[:,4]>a[:,3]).mean():.2f} | {np.median(a[:,5]):6.1f} {a[:,6].sum():5.0f}')
print('\n同一輪配對差，遺失筆數：平均 ± 95%')
def pr(n, d): print(f'  {n:34s} {d.mean():+.2f} ± {1.984*d.std(ddof=1)/len(d)**.5:.2f}')
l = {v: a[:, 0] for v, a in L.items()}
for a, b in (('A', 'B'), ('A', 'A_wait'), ('B_nowait', 'B'), ('A', 'B_nowait'), ('A_wait', 'B'), ('B', 'B_wait200')): pr(f'{b} − {a}', l[b] - l[a])
print('\n為何少於 10 筆：較晚就緒的節點決定遺失')
for v in arms:
    a = L[v]; late = np.maximum(a[:, 3], a[:, 4]); pr(f'{v} 的 max(signer,verifier) − A（ms）', late - np.maximum(L['A'][:, 3], L['A'][:, 4])); print('     遺失與 max(就緒) 的相關', np.corrcoef(a[:, 0], late)[0, 1].round(2), ' 遺失×10ms − max(就緒) 中位', np.median(a[:, 0] * 10 - late).round(1), 'ms')
a = L['B_nowait']; w = np.maximum(a[:, 3], a[:, 4] + 100) - np.maximum(a[:, 3], a[:, 4]); print(f'  依 B_nowait 的就緒時間計算，verifier 晚 100 ms 會讓較晚就緒的時間平均延後 {w.mean():.1f} ms')
for v in arms:
    a = L[v]; r = a[:, 5] - np.maximum(a[:, 3], a[:, 4]); print(f'  {v}: 兩端就緒後到首筆送達 中位 {np.median(r):.1f} ms；補送救回（>10ms）的平均筆數 {a[:, 6].mean():.2f}；有補送的啟動 {(a[:, 6] > 0).mean():.2f}')

print('\n每秒檢查'); T = {}; dur = []; hit = []; other = []; per = []
for f in sorted((O / 'tick').glob('*.npz')):
    v, i, _ = f.name.split('.'); d = np.load(f); g, s = d['runner_verified'], d['runner_sent0']; x = (g - s) / 1e6; T[v, int(i)] = [*np.percentile(x[100:], (50, 95, 99, 99.9)), (x[100:]).max(), (g == 0).sum()]
    if v == 'B_tick':
        t = d['ticks']; dur += list((t[:, 1] - t[:, 0]) / 1e6); m = np.zeros(len(s), bool)
        for b, e in t: m |= (s < e) & (g > b)
        m[:100] = False; o = ~m; o[:100] = False
        if m.any(): hit += list(x[m]); other += list(x[o]); per.append((np.median(x[m]) - np.median(x[o]), m.sum()))
dur = np.array(dur); print(f'  檢查 {len(dur)} 次，每次耗時 ms：中位 {np.median(dur):.3f} p99 {np.percentile(dur, 99):.3f} 最大 {dur.max():.3f}')
print(f'  與檢查重疊的訊息 {len(hit)} 筆（占 {len(hit)/(len(hit)+len(other)):.2%}）p50 {np.median(hit):.3f} max {max(hit):.3f}；其他 {len(other)} 筆 p50 {np.median(other):.3f} p99 {np.percentile(other, 99):.3f} max {max(other):.3f}')
n = max(i for _, i in T) + 1; a, b = (np.array([T[v, i] for i in range(n)]) for v in ('B_notick', 'B_tick'))
print('  遺失', a[:, 5].sum(), b[:, 5].sum())
for j, q in enumerate(('p50', 'p95', 'p99', 'p99.9', 'max')): e = (b - a)[:, j]; print(f'  有檢查 − 無檢查 {q}: {e.mean():+.3f} ± {2.145*e.std(ddof=1)/n**.5:.3f} ms（{n} 對，每段 2,000 筆）')

print('\n停住 signer 1.5 秒（UDPv4）')
for f in sorted((O / 'stall').glob('*.npz')):
    d = np.load(f); g, s = d['runner_verified'], d['runner_sent0']; x = (g - s)[g > 0] / 1e6; print(f'  {f.name[:-4]:12s} 送出 {len(s)} 遺失 {(g == 0).sum()} 送達的最大延遲 {x.max():.0f} ms 其中 >500 ms {(x > 500).sum()} 筆 非OK {(d["runner_events"][:, 2] != 0).sum()} 丟棄警告 {d["drops"]}')

print('\n遺失換算 ms（筆數×10）減去較晚就緒時間，平均；依該次啟動有沒有補送（>10 ms）分開')
for v in arms:
    a = L[v]; e = a[:, 0] * 10 - np.maximum(np.maximum(a[:, 3], a[:, 4]), 0); k = a[:, 6] > 0
    print(f'  {v:10s} 全部 {e.mean():+.1f}；有補送 {k.sum()} 次 {e[k].mean():+.1f}；沒有補送 {(~k).sum()} 次 {e[~k].mean():+.1f}')
