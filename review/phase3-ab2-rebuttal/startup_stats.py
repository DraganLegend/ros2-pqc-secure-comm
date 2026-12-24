import json, sys, numpy as np
D = {}
for pyc, a, r, i, m, n, y in json.load(open(sys.argv[1])): D.setdefault((pyc, r, a), {})[i] = (m, n - m, y - n, y)
for pyc in (0, 1):
    for r in ('signer', 'verifier'):
        print(f'{r}，{"有" if pyc else "無"}位元組碼快取；ms：匯入 建節點 其餘初始化 總計 | 總計與 A 的配對差、與 B 的配對差（95%）')
        X = {a: np.array([v for _, v in sorted(D[pyc, r, a].items())]) for a in ('A', 'C', 'B', 'B_nolog', 'B_nolog_all')}; n = len(X['A'])
        f = lambda d: f'{np.median(d):+6.1f}（平均 {d.mean():+.1f} ± {2.02*d.std(ddof=1)/n**.5:.1f}）'
        for a, x in X.items(): print(f'  {a:12s}', *(f'{v:7.1f}' for v in np.median(x, 0)), '|', f(x[:, 3] - X['A'][:, 3]), f(x[:, 3] - X['B'][:, 3]))
