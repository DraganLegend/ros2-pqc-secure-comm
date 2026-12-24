"""用法：clock_stats.py <clock_matrix 的結果目錄>。依 PLAN.md 的定義比較每秒檢查附近的命令。"""
import sys
from pathlib import Path

import numpy as np

raw = Path(sys.argv[1])
T = {5: 2.776, 6: 2.571, 8: 2.365, 10: 2.262}
VARIANTS = ['none', 'write', 'thread', 'slow']
rounds = sorted(int(p.stem.split('.')[1]) for p in raw.glob('off.*.npz'))


def load(mode, r):
    d = np.load(raw / f'{mode}.{r}.npz')
    sent, e2e = d['runner_sent0'][100:], (d['runner_verified'] - d['runner_sent0'])[100:] / 1e6
    assert (d['runner_verified'] > 0).all() and (d['runner_events'][:, 2] == 0).all() and not d['runner_duplicates'].any()
    ticks = d['verifier_ticks']
    keep = (ticks[:, 0] > sent[0] + 5e6) & (ticks[:, 0] < sent[-1] - 5e6)
    begin, length, chosen = ticks[keep, 0], (ticks[keep, 1] - ticks[keep, 0]) / 1e6, d['verifier_chosen'][keep]
    nearest = np.abs(sent[:, None] - begin[None]).argmin(1)
    dt = (sent - begin[nearest]) / 1e6  # 負值：在每秒檢查開始前送出
    return dict(e2e=e2e, dt=dt, chosen=chosen[nearest], extra=e2e - np.median(e2e[np.abs(dt) > 20]), length=length,
                writes=np.diff(d['verifier_writes'], axis=1).ravel() / 1e6 if len(d['verifier_writes']) else np.array([]))


data = {m: [load(m, r) for r in rounds] for m in ('off', 'auto', 'mix')}


def window(x, lo=-3, hi=1, variant=None):
    pick = (x['dt'] >= lo) & (x['dt'] < hi)
    if variant is not None:
        pick &= x['chosen'] == VARIANTS.index(variant)
    return x['extra'][pick]


def paired(a, b):
    d = np.array(b) - np.array(a)
    half = T[len(d)] * d.std(ddof=1) / len(d) ** .5
    return f'{d.mean():+.3f} ± {half:.3f} ms，{max((d > 0).sum(), (d < 0).sum())}/{len(d)} 輪同向'


print('主要：視窗內命令的平均多出量（ms）')
off, auto = ([window(x).mean() for x in data[m]] for m in ('off', 'auto'))
print(f'  off {np.mean(off):+.3f}  auto {np.mean(auto):+.3f}  auto − off {paired(off, auto)}  每次啟動視窗內約 {np.mean([len(window(x)) for x in data["auto"]]):.0f} 筆')
print('mix（同一行程內，每秒隨機）')
mix = {v: [window(x, variant=v).mean() for x in data['mix']] for v in VARIANTS}
for v in VARIANTS:
    n = sum(len(window(x, variant=v)) for x in data['mix'])
    print(f'  {v:6s} 平均 {np.mean(mix[v]):+.3f}（{n} 筆）' + ('' if v == 'none' else f'  − none {paired(mix["none"], mix[v])}'))
print('依送出時間相對每秒檢查開始（ms）的多出量：中位／平均／p95／最大（全部輪合併）')
for lo in range(-6, 5):
    row = [np.concatenate([window(x, lo, lo + 1) for x in data[m]]) for m in ('off', 'auto')]
    print(f'  [{lo:+d},{lo + 1:+d})  ' + '   '.join(f'{m} n={len(v)} {np.median(v):+.2f}／{v.mean():+.2f}／{np.percentile(v, 95):+.2f}／{v.max():+.2f}' for m, v in zip(('off', 'auto'), row)))
print('視窗外（離每秒檢查 20 ms 以上）與整體端到端，每輪值平均（ms）')
for q in (50, 95, 99, 99.9):
    a, b = ([np.percentile(x['e2e'], q) for x in data[m]] for m in ('off', 'auto'))
    print(f'  p{q:<5} off {np.mean(a):.3f}  auto {np.mean(b):.3f}  差 {paired(a, b)}')
for m in data:
    print(m, '每秒檢查耗時 ms 中位／p99', *(f'{np.percentile(np.concatenate([x["length"] for x in data[m]]), q):.3f}' for q in (50, 99)),
          '寫檔耗時中位／最大', *([f'{np.median(w):.3f}', f'{w.max():.3f}'] if len(w := np.concatenate([x['writes'] for x in data[m]])) else ['無']),
          '視窗內最慢一筆 e2e', f'{max(x["e2e"][(x["dt"] >= -3) & (x["dt"] < 1)].max() for x in data[m]):.2f}', '全部最慢', f'{max(x["e2e"].max() for x in data[m]):.2f}')

# 事後：改以 signed 發布完成的時間對齊，看哪一段在等
print('事後分析：signed 發布完成時間相對每秒檢查開始（ms）；中位多出量，n；全部輪合併')
STEPS = {'端到端': ('sent', 'verified'), 'signed 傳輸到 callback': ('signed', 'callback'), '驗證到發布': ('callback', 'publish'), 'verified 傳輸': ('publish', 'verified')}


def aligned(kind):
    """kind：off、auto，或 mix 內的變體。回傳 dt 與各段多出量。"""
    out = {k: [] for k in ('dt', *STEPS)}
    for r in rounds:
        d = np.load(raw / f'{"mix" if kind in VARIANTS else kind}.{r}.npz')
        for role in ('signer', 'verifier'):
            assert (d[f'{role}_tag'] == np.arange(len(d['runner_sent0']))).all()
        t = {'sent': d['runner_sent0'], 'signed': d['signer_publish_end'], 'callback': d['verifier_callback_begin'],
             'publish': d['verifier_publish_begin'], 'verified': d['runner_verified']}
        t = {k: v[100:] for k, v in t.items()}
        ticks = d['verifier_ticks'][:, 0]
        near = np.abs(t['signed'][:, None] - ticks[None]).argmin(1)
        dt = (t['signed'] - ticks[near]) / 1e6
        pick = np.abs(dt) < 4
        if kind in VARIANTS:
            pick &= d['verifier_chosen'][near] == VARIANTS.index(kind)
        out['dt'].append(dt[pick])
        for k, (a, b) in STEPS.items():
            x = (t[b] - t[a]) / 1e6
            out[k].append((x - np.median(x[np.abs(dt) > 20]))[pick])
    return {k: np.concatenate(v) for k, v in out.items()}


sets = {k: aligned(k) for k in ('off', 'auto', 'write', 'slow')}
for lo in np.arange(-1.5, 2.5, .5):
    print(f'  [{lo:+.1f},{lo + .5:+.1f})')
    for k, s in sets.items():
        p = (s['dt'] >= lo) & (s['dt'] < lo + .5)
        print(f'     {k:5s} n={p.sum():3d}  ' + '  '.join(f'{name} {np.median(s[name][p]):+.2f}' for name in STEPS) + f'  端到端最大 {s["端到端"][p].max():+.2f}')
