#!/usr/bin/env python3
"""把計時開啟的端到端拆成首尾相接的各段，比較 SROS2 開與關。事後分析，不是事前指定的指標。

  sros2_chain.py <raw 目錄>

各段逐筆相加等於端到端，所以平均值可以相加，百分位數不行。另列冷啟動的遺失分布。
"""
import sys
from pathlib import Path

import numpy as np

from analyze_ab import T, WARM, by_message

raw = Path(sys.argv[1])
POINTS = [('命令來源發布 raw', 'sent1'), ('raw 傳輸到 signer', ('signer', 'callback_begin')), ('signer 編碼前檢查', ('signer', 'encode_begin')),
          ('編碼', ('signer', 'sign_begin')), ('簽章', ('signer', 'sign_end')), ('簽章後到發布前', ('signer', 'publish_begin')),
          ('發布 signed', ('signer', 'publish_end')), ('signed 傳輸到 verifier', ('verifier', 'callback_begin')),
          ('驗證', ('verifier', 'publish_begin')), ('發布 verified', ('verifier', 'publish_end')), ('verified 傳輸到接收端', 'verified')]


def chain(version, r):
    parts = []
    for path in sorted(raw.glob(f'{version}_on.{r}.*.npz')):
        d = dict(np.load(path))
        at = [d['runner_sent0'].astype(float)]
        for _, p in POINTS:
            at.append(d[f'runner_{p}'].astype(float) if isinstance(p, str) else by_message(d, *p))
        parts.append(np.diff(np.array(at), axis=0)[:, WARM:] / 1e6)
    x = np.concatenate(parts, axis=1)
    assert not np.isnan(x).any()
    return x


rounds = sorted({int(p.name.split('.')[1]) for p in raw.glob('A_on.*.npz')})
data = {v: [chain(v, r) for r in rounds] for v in 'AB'}
n = len(rounds)
print(f'每輪 {data["A"][0].shape[1]} 筆，{n} 輪；ms')
print('段 | A 平均 | B 平均 | 平均值差 ± 95% | 同向輪數 | A p50 | B p50 | p50 差 ± 95%')


def row(name, pick):
    a, b = ([pick(x) for x in data[v]] for v in 'AB')
    out = []
    for stat in (np.mean, np.median):
        sa, sb = np.array([stat(x) for x in a]), np.array([stat(x) for x in b])
        diff = sb - sa
        out.append((sa.mean(), sb.mean(), diff.mean(), T[n] * diff.std(ddof=1) / n ** .5, max((diff > 0).sum(), (diff < 0).sum())))
    m, p = out
    print(f'{name} | {m[0]:.3f} | {m[1]:.3f} | {m[2]:+.3f} ± {m[3]:.3f} | {m[4]}/{n} | {p[0]:.3f} | {p[1]:.3f} | {p[2]:+.3f} ± {p[3]:.3f}')


for i, (name, _) in enumerate(POINTS):
    row(name, lambda x, i=i: x[i])
row('端到端', lambda x: x.sum(axis=0))

print('\n冷啟動每次遺失筆數')
for v in 'AB':
    lost = np.concatenate([np.load(raw / f'{v}_cold.{r}.npz')['runner_verified'] == 0 for r in rounds])
    c = lost.sum(axis=1)
    lead = all(not l[k:].any() for l, k in zip(lost, c))
    print(f'{v}: 啟動 {len(c)}，平均 {c.mean():.2f}，中位 {np.median(c):.0f}，最少 {c.min()}，最多 {c.max()}，全部是開頭連續一段：{lead}')
bad = [p.name for p in raw.glob('*.npz') if (np.load(p)['clock_state_files'] != 1).any()]
print('狀態檔數量不是 1 的檔案：', bad)
