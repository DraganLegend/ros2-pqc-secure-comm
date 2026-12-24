#!/usr/bin/env python3
"""Percentiles per round and the ratio to a reference condition. Usage: analyze.py DIR [REFERENCE ...]"""
import json
import math
import statistics
import sys
from pathlib import Path

root = Path(sys.argv[1])
meta = json.loads((root / 'meta.json').read_text())
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}
QUANTILES = {'p50': .5, 'p95': .95, 'p99': .99, 'max': 1}


def pick(values, q):
    return values[min(len(values) - 1, math.ceil(q * len(values)) - 1)] / 1000


result = {}
print('| condition | round | n | lost | p50 | p95 | p99 | max (us) |\n|---|---|---|---|---|---|---|---|')
for name in meta['conditions']:
    result[name] = []
    for number in range(meta['rounds']):
        path = root / f'{name}.{number}.txt'
        if not path.exists():
            continue
        raw = [int(line.split()[1]) for line in path.read_text().splitlines()]
        good = sorted(v for v in raw if v >= 0)
        if not good:
            print(f'| {name} | {number} | 0 | {len(raw)} | - | - | - | - |')
            continue
        row = {key: pick(good, q) for key, q in QUANTILES.items()}
        result[name].append(row)
        print(f'| {name} | {number} | {len(good)} | {len(raw) - len(good)} | '
              + ' | '.join(f'{row[k]:.1f}' for k in QUANTILES) + ' |')

for reference in sys.argv[2:] or meta['conditions'][:1]:
    print(f'\nSpeed-up over {reference}: geometric mean of the per-round ratios [95% interval]\n')
    print('| condition | p50 | p95 | p99 |\n|---|---|---|---|')
    for name in meta['conditions']:
        if name == reference:
            continue
        cells = []
        for key in ('p50', 'p95', 'p99'):
            logs = [math.log(a[key] / b[key]) for a, b in zip(result[reference], result[name])]
            mean = statistics.fmean(logs)
            if len(logs) > 1:
                half = T95[min(9, len(logs) - 1)] * statistics.stdev(logs) / math.sqrt(len(logs))
                cells.append(f'{math.exp(mean):.1f}x [{math.exp(mean - half):.1f}, {math.exp(mean + half):.1f}]')
            else:
                cells.append(f'{math.exp(mean):.1f}x')
        print(f'| {name} | ' + ' | '.join(cells) + ' |')
