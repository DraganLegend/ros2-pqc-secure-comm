#!/usr/bin/env python3
"""彙整 run_product_bench.sh 的 CSV。用法：product_summary.py <目錄>"""
import csv
import sys
from pathlib import Path
from analyze import pct

for mode in ('plain', 'app_sig'):
    files = sorted(Path(sys.argv[1]).glob(f'{mode}.*.csv'))
    runs = [(f.name, [(int(r['sequence']), int(r['e2e_ns']) / 1e6, int(r['result_code'])) for r in csv.DictReader(open(f))]) for f in files]
    v = [e for _, rows in runs for _, e, _ in rows]
    print(f'{mode}: runs={len(runs)} n={len(v)}/{100 * len(runs)} p50={pct(v, .5):.3f} p95={pct(v, .95):.3f} p99={pct(v, .99):.3f} max={max(v):.3f} '
          f'非0 result={sum(c != 0 for _, rows in runs for *_, c in rows)}')
    for name, rows in runs:
        missing = sorted(set(range(100)) - {s for s, *_ in rows})
        slow = [(s, round(e, 1)) for s, e, _ in rows if e > 10]
        if missing or slow:
            print(f'  {name}: 缺 {missing}；>10 ms {slow}')
