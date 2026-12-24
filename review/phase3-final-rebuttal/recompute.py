"""用法：recompute.py <A/B 的 raw 目錄>。不使用 analyze_ab.py，獨立重算主要指標、完整性與「線索一」。"""
import sys
import time
from pathlib import Path

import numpy as np

raw, T6 = Path(sys.argv[1]), 2.5706
q, bad, began = {}, [], []
for v in 'AB':
    for s in ('off', 'on'):
        rows = []
        for r in range(6):
            ms = []
            for c in range(5):
                d = np.load(raw / f'{v}_{s}.{r}.{c}.npz')
                sent, got = d['runner_sent0'], d['runner_verified']
                bad.append([(got == 0).sum(), (d['runner_events'][:, 2] != 0).sum(), d['runner_duplicates'].sum(), int(not d['meta_ready']),
                            int(d['meta_sigkill']), abs(int(d['clock_state_files']) - (v == 'B')), len(sent) != 2100])
                ms.append((got - sent)[100:] / 1e6)
                began.append(float(d['meta_began']))
            rows.append(np.percentile(np.concatenate(ms), [50, 95, 99]))
        q[v, s] = np.array(rows)


def show(name, d):
    half = T6 * d.std(ddof=1) / 6 ** .5
    ok = abs(d.mean()) > d.std(ddof=1) and abs(d.mean()) > half
    print(f'{name}: {d.mean():+.4f} [{d.mean() - half:+.4f}, {d.mean() + half:+.4f}] 變大 {(d > 0).sum()}/6 {"PROVEN" if ok else "NOT PROVEN"}  每輪 {np.round(d, 3)}')


for i, p in enumerate(('p50', 'p95', 'p99')):
    off, on = (q['B', s][:, i] - q['A', s][:, i] for s in ('off', 'on'))
    show(f'關 {p}', off), show(f'開 {p}', on), show(f'兩者平均 {p}', (off + on) / 2)
print('120 段的遺失、非 OK、重複、未就緒、SIGKILL、狀態檔不符、筆數不符：', np.sum(bad, 0))
cold = {v: [np.load(raw / f'{v}_cold.{r}.npz') for r in range(6)] for v in 'AB'}
lost = {v: np.array([(d['runner_verified'] == 0).sum(1) for d in cold[v]]) for v in 'AB'}
show('冷啟動每 100 次遺失', (lost['B'].sum(1) - lost['A'].sum(1)).astype(float))
for v in 'AB':
    lead = all(not (row[k:] == 0).any() for d, ks in zip(cold[v], lost[v]) for row, k in zip(d['runner_verified'], ks))
    print(v, f'每次平均 {lost[v].mean():.2f} 中位 {np.median(lost[v]):.0f} 最多 {lost[v].max()} 開頭連續 {lead}',
          '非OK', sum(d['non_ok'].sum() for d in cold[v]), '重複', sum(d['runner_duplicates'].sum() for d in cold[v]), '狀態檔', sum(d['clock_state_files'].sum() for d in cold[v]))
    began += [float(d['meta_began']) for d in cold[v]]
print('最早開始', time.strftime('%F %TZ', time.gmtime(min(began))))
