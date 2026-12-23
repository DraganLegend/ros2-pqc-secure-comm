#!/usr/bin/env python3
"""分析 repo 既有的 docs/benchmark_app_sig.csv。用法：history.py <csv> [發佈週期 ms，預設 50]"""
import csv
import sys
from analyze import pct

rows = list(csv.DictReader(open(sys.argv[1])))
period = float(sys.argv[2]) if len(sys.argv) > 2 else 50.0
age = {int(r['sequence']): int(r['age_ns']) / 1e6 for r in rows}
show = lambda v: ' '.join(f'{pct(v, p):.3f}' for p in (.5, .95, .99, 1))
print(f'n={len(rows)} 缺 sequence={sorted(set(range(100)) - set(age))} e2e_ns 全等於 age_ns={all(r["e2e_ns"] == r["age_ns"] for r in rows)}')
print('全部 p50/p95/p99/max    ', show(list(age.values())))
print('去除 sequence 1-4       ', show([a for s, a in age.items() if s > 4]))
print('推算 verifier 開始處理時間 = 週期*(seq-1) + age（ms，以 seq 1 簽章時間為 0）')
print('  ' + '，'.join(f'seq{s}={period * (s - 1) + age[s]:.1f}' for s in sorted(age)[:7]))
