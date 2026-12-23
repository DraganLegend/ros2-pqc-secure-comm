"""獨立重算（不匯入 analyze.py）。用法：recompute.py <raw 目錄>"""
import sys, numpy as np
from pathlib import Path
R = Path(sys.argv[1]); D = {}
for f in sorted(R.glob('*.npz')):
    n, b, _ = f.name.split('.'); D[n, int(b)] = f
names = sorted({n for n, _ in D})
def e2e(d): g, s = d['runner_verified'].astype(float), d['runner_sent0'].astype(float); return np.where(g > 0, g - s, np.nan) / 1e6
rows = []
for (n, b), f in D.items():
    if n == 'floor': continue
    d = np.load(f); x = e2e(d); cold = n.startswith('cold'); y = x if cold else x[100:]; v = y[~np.isnan(y)]
    cpu = np.nan if cold else (d['runner_sched'][1] - d['runner_sched'][0])[:, 0].sum() / 1e3 / 10000
    rows.append((float(d['meta_began']), n, b, len(y), int(np.isnan(y).sum()), *np.percentile(v, [50, 95, 99]), v.max(), int((v > 10).sum()), cpu, float(d['meta_load'])))
rows.sort(); t0 = rows[0][0]
print('A. 依開始時間：分鐘 條件.回合 筆數 遺失 p50 p95 p99 max >10ms 節點CPU us/筆 負載')
for t, n, b, *r in rows: print(f'{(t - t0) / 60:6.1f} {n + "." + str(b):16s} {r[0]} {r[1]:5d} ' + ' '.join(f'{v:7.3f}' for v in r[2:6]) + f' {r[6]:5d} {r[7]:7.0f} {r[8]:5.2f}')
