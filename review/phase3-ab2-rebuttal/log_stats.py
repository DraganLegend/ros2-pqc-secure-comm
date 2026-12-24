"""用法：log_stats.py <run.sh 的輸出目錄>：C、B、B_nolog 冷啟動比較"""
import sys, numpy as np
from pathlib import Path
C = {}
for f in (Path(sys.argv[1]) / 'log').glob('*.npz'):
    v, i, _ = f.name.split('.'); d = np.load(f); g, s = d['runner_verified'], d['runner_sent0']; C[v, int(i)] = ((g == 0).sum(), (d['runner_events'][:, 2] != 0).sum(), (d['ready_signer'] - s[0]) / 1e6, (d['ready_verifier'] - s[0]) / 1e6)
n = max(i for _, i in C) + 1; L = {v: np.array([C[v, i] for i in range(n)], float) for v in ('C', 'B', 'B_nolog')}
for v, a in L.items(): print(f'{v:8s} {n} 次 遺失平均 {a[:,0].mean():.2f} 中位 {np.median(a[:,0]):.0f} 非OK {a[:,1].sum():.0f} 就緒中位 ms signer {np.median(a[:,2]):.1f} verifier {np.median(a[:,3]):.1f}')
for x, y in (('C', 'B'), ('B_nolog', 'B'), ('C', 'B_nolog')):
    d = L[y] - L[x]; print(f'{y} − {x}：' + '；'.join(f'{k} {d[:,j].mean():+.2f} ± {1.972*d[:,j].std(ddof=1)/n**.5:.2f}' for j, k in ((0, '遺失筆數'), (2, 'signer 就緒 ms'), (3, 'verifier 就緒 ms'))))
