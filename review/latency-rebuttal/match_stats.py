"""用法：match_stats.py <match_*.csv...>。gap = 接收端配對時刻 − 發佈端配對時刻。"""
import csv, sys
from collections import defaultdict
from math import comb
q = lambda v, p: sorted(v)[min(len(v) - 1, int(p * len(v)))]
d = defaultdict(list)
for f in sys.argv[1:]:
    for r in csv.DictReader(open(f)): d[r['cond'], f, r['rep']].append(r)
by = defaultdict(list)
for (c, *_), rows in d.items():
    if not rows[0]['sub_match']: print('無配對', c); continue
    pm, sm = float(rows[0]['pub_match']), float(rows[0]['sub_match']); s0 = float(rows[0]['sent'])
    lat = [float(r['recv']) - float(r['sent']) if r['recv'] else None for r in rows]
    by[c].append(dict(gap=sm - pm, early=s0 < sm, first=lat[0], mx=max((x for x in lat if x is not None), default=None), lost=lat.count(None), after=float(rows[0]['recv']) - sm if rows[0]['recv'] else None))
T = lambda x: x['mx'] is None or x['mx'] > 10 or x['lost'] > 0
print('條件 | 執行 | 首筆早於接收端配對 → 停頓或遺失 | 首筆晚於接收端配對 → 停頓或遺失 | 受阻者：首筆延遲 min/中位/max | gap 中位/max | 接收端配對後多久才收到首筆 min/中位/max | 遺失筆數')
f = lambda v, *p: '/'.join(f'{q(v, k):.1f}' for k in p) if v else '-'
E = [0, 0]; L = [0, 0]
for c, v in sorted(by.items()):
    e, l = [x for x in v if x['early']], [x for x in v if not x['early']]; b = [x for x in e if x['first'] and x['first'] > 10]
    E[0] += sum(map(T, e)); E[1] += len(e); L[0] += sum(map(T, l)); L[1] += len(l)
    print(c, '|', len(v), '|', f'{sum(map(T, e))}/{len(e)}', '|', f'{sum(map(T, l))}/{len(l)}', '|', f([x['first'] for x in b], 0, .5, 1), '|', f([x['gap'] for x in b], .5, 1), '|', f([x['after'] for x in b], 0, .5, 1), '|', sum(x['lost'] for x in v))
print('合計 首筆早於接收端配對', E, '首筆晚於接收端配對', L)
A = [x for v in by.values() for x in v]
for name, g in [('gap >= 2 ms 且首筆較早', [x for x in A if x['early'] and x['gap'] >= 2]), ('0 < gap < 2 ms 且首筆較早（接近輪詢與回呼誤差）', [x for x in A if x['early'] and x['gap'] < 2])]:
    print(name, f'{sum(map(T, g))}/{len(g)} 受阻')
