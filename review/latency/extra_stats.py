#!/usr/bin/env python3
"""報告引用的補充統計，讀取 data/messages.csv.gz。用法：extra_stats.py <messages.csv.gz>"""
import csv
import gzip
import sys
from collections import defaultdict
from math import comb
from analyze import SEGS, pct

rows = list(csv.DictReader(gzip.open(sys.argv[1], 'rt')))
by = defaultdict(list)
for r in rows:
    for k in ['idx', 'rep'] + SEGS + ['age', 'verify_ns', 'e2e_verified']:
        r[k] = int(r[k]) if r[k] != '' else None
    by[r['cond']].append(r)


def fisher(a, n, b, m):
    """雙尾 Fisher：a/n 對 b/m。"""
    k, p = a + b, lambda x: comb(n, x) * comb(m, a + b - x) / comb(n + m, a + b)
    return sum(p(x) for x in range(max(0, k - m), min(n, k) + 1) if p(x) <= p(a) * (1 + 1e-9))


def bad_runs(c, key='e2e_verified'):
    return {r['rep'] for r in by[c] if (r[key] or 0) > 10e6}


print('E1. 出現 e2e > 10 ms 的 run 數，對照 matched（Fisher 雙尾）')
m = len(bad_runs('matched'))
for c in ['cold', 'cold_nocrypto', 'cold_precrypto', 'ann100', 'ack70']:
    print(f'  {c}: {len(bad_runs(c))}/30 對 matched {m}/30，p={fisher(len(bad_runs(c)), 30, m, 30):.4f}')
same = ['cold', 'ann100', 'ack70']  # 設定等同預設值的三組
n = sum(len(bad_runs(c)) for c in same)
print(f'  預設設定三組合併 {n}/90 對 matched {m}/30，p={fisher(n, 90, m, 30):.4f}')
print(f'  cold_nocrypto 對 cold，p={fisher(len(bad_runs("cold_nocrypto")), 30, len(bad_runs("cold")), 30):.4f}')

print('E2. runner 看得到的長尾 run，與產品 age_ns 看得到的（>10 ms）')
for c in ['cold', 'cold_1cpu', 'cold_nocrypto', 'cold_precrypto', 'ann100', 'ack70']:
    a, b = bad_runs(c), bad_runs(c, 'age')
    print(f'  {c}: e2e {len(a)}，age {len(b)}，只在 e2e 出現 {len(a - b)}')

print('E3. age 佔真實 e2e 的比例（warm，逐訊息配對）')
w = [r for r in by['warm'] if r['e2e_verified']]
print(f'  e2e p50={pct([r["e2e_verified"] for r in w], .5) / 1e6:.3f} age p50={pct([r["age"] for r in w], .5) / 1e6:.3f} '
      f'差值 p50={pct([r["e2e_verified"] - r["age"] for r in w], .5) / 1e6:.3f} ms；比例 p50={pct([r["age"] / r["e2e_verified"] for r in w], .5):.3f}')

print('E4. 首筆與其後的密碼運算（ms），每 run 第一筆成功者')
for c in ['matched', 'cold', 'cold_precrypto', 'warm']:
    first, rest, seen = defaultdict(list), defaultdict(list), set()
    for r in by[c]:
        if r['sign'] is None or r['verify'] is None:
            continue
        for k in ('sign', 'verify'):
            (rest if r['rep'] in seen else first)[k].append(r[k])
        seen.add(r['rep'])
    print(f'  {c}: ' + '；'.join(f'{k} 首筆 p50={pct(first[k], .5) / 1e6:.2f} max={max(first[k]) / 1e6:.2f}，其後 p50={pct(rest[k], .5) / 1e6:.2f} max={max(rest[k]) / 1e6:.2f}' for k in ('sign', 'verify')))

print('E5. 產品 verify_ns 對照純 backend.verify（warm）')
print(f'  verify_ns p50={pct([r["verify_ns"] for r in w], .5) / 1e6:.3f}，backend.verify p50={pct([r["verify"] for r in w], .5) / 1e6:.3f} ms')

print('E6. signer sequence 與 runner 編號不同的訊息（product 啟動方式的各條件）')
for c in ['cold', 'cold_nocrypto', 'cold_precrypto', 'cold_1cpu', 'cold_burn8', 'ann100', 'ack70']:
    ss = [r for r in by[c] if r['seq'] != '']
    off = {r['rep'] for r in ss if int(r['seq']) != r['idx']}
    print(f'  {c}: {len(off)}/30 次執行錯位，{sum(int(r["seq"]) != r["idx"] for r in ss)}/{len(ss)} 筆')

print('E7. 任一段遺失的 run 數（這類 run 在未修改的 latency_runner 會卡住）')
for c in ['cold', 'cold_1cpu', 'cold_burn8', 'ann100', 'ack70', 'matched', 'warm', 'warm_burn8']:
    print(f'  {c}: {len({r["rep"] for r in by[c] if r["lost_at"]})}/{len({r["rep"] for r in by[c]})}')
