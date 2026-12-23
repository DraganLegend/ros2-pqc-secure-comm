"""不匯入原作者程式碼，從 probe_json.tgz、product_bench.tgz 與歷史 CSV 重算。用法：recompute.py <data 目錄> <repo>"""
import csv, io, json, re, statistics as st, sys, tarfile
from collections import defaultdict
from math import comb
D, REPO = sys.argv[1:3]
q = lambda v, p: (lambda s, k: s[int(k)] + (k - int(k)) * (s[min(int(k) + 1, len(s) - 1)] - s[int(k)]))(sorted(v), (len(v) - 1) * p)
def fisher(a, n, b, m):
    f = lambda x: comb(n, x) * comb(m, a + b - x) / comb(n + m, a + b)
    return sum(f(x) for x in range(max(0, a + b - m), min(n, a + b) + 1) if f(x) <= f(a) * (1 + 1e-9))
runs = defaultdict(dict)
with tarfile.open(f'{D}/probe_json.tgz') as t:
    for m in t:
        if m.name.endswith('.json'):
            c, r, role, _ = m.name.split('/')[-1].split('.')
            runs[c, int(r)][role] = json.load(t.extractfile(m))
M = defaultdict(list)
for (c, r), d in sorted(runs.items()):
    sig = {m['idx']: m for m in d['signer']['msgs'] if 'pub0' in m}
    ver = {m['idx']: m for m in d['verifier']['msgs']}
    for k, (t0, matched) in d['runner']['sent'].items():
        k = int(k)
        if k >= 10**6: continue
        s, v, e = sig.get(k), ver.get(k), d['runner']['verified'].get(str(k))
        M[c].append(dict(rep=r, idx=k, e2e=(e - t0) / 1e6 if e else None, s=s, v=v, rm=matched,
            ev=bool(s) and str(s['seq']) in d['runner']['events'],
            raw=(s['rcv'] - d['signer']['off0'] - t0) / 1e6 if s else None,
            sgn=(v['rcv'] - d['verifier']['off0'] - s['pub0']) / 1e6 if s and v else None))
print('1. 每條件：執行數 送出 e2e筆數 p50 p95 p99 max | 任一段遺失的執行數 | >10ms 執行數')
bad = {}
for c, rows in M.items():
    e = [x['e2e'] for x in rows if x['e2e'] is not None]
    bad[c] = {x['rep'] for x in rows if (x['e2e'] or 0) > 10}
    lost = {x['rep'] for x in rows if not (x['s'] and x['v'] and x['ev'])}
    print(f"{c:16s} {len({x['rep'] for x in rows}):3d} {len(rows)} {len(e)} " + ' '.join(f'{q(e, p):.3f}' for p in (.5, .95, .99, 1)) + f' | {len(lost)} | {len(bad[c])}')
B = {c: len(v) for c, v in bad.items()}
print('\n2. Fisher 雙尾')
for a, b in [('cold', 'matched'), ('cold_precrypto', 'cold'), ('ann100', 'cold'), ('ann100', 'ack70'), ('cold_nocrypto', 'cold')]:
    print(f'{a} {B[a]}/30 對 {b} {B[b]}/30 p={fisher(B[a], 30, B[b], 30):.4f}')
print('三組合併對 matched p=%.5f' % fisher(sum(B[c] for c in ('cold', 'ann100', 'ack70')), 90, B['matched'], 30))
print('\n3. 首筆受阻的執行：受阻段落（raw / signed）與該段延遲 ms、publish 當下發佈端是否已配對')
for c in ('ack10', 'cold', 'ann20', 'ann100', 'ann300', 'ack70', 'ack200'):
    seg = []
    for r in sorted({x['rep'] for x in M[c]}):
        for name in ('raw', 'sgn'):
            hit = [x for x in M[c] if x['rep'] == r and (x[name] or 0) > 10]
            if hit:
                x = max(hit, key=lambda x: x[name]); mt = x['rm'] if name == 'raw' else x['s']['pub_matched']
                seg.append((round(x[name], 1), name, x['idx'], mt))
    vals = [s[0] for s in seg]
    print(c, 'n=%d 中位=%.1f' % (len(vals), st.median(vals)) if vals else c, sorted(seg))
print('\n4. age / e2e 比例（逐筆，中位、p5、p95）；差值中位 ms')
for c in ('warm', 'warm_nocrypto', 'warm_1cpu', 'warm_burn8', 'matched', 'cold'):
    p = [(x['v']['age_ns'] / 1e6, x['e2e']) for x in M[c] if x['e2e'] and x['v']]
    z = [a / b for a, b in p]
    print(f"{c:14s} n={len(p)} {q(z, .5):.3f} {q(z, .05):.3f} {q(z, .95):.3f} 差 {q([b - a for a, b in p], .5):.3f}；中位數相除 {q([a for a, _ in p], .5) / q([b for _, b in p], .5):.3f}")
z = [st.median([x['v']['age_ns'] / 1e6 / x['e2e'] for x in M['warm'] if x['rep'] == r and x['e2e']]) for r in range(10)]
print('warm 各次執行的中位比例:', ' '.join(f'{v:.3f}' for v in z))
print('ack200 age max ms', max(x['v']['age_ns'] for x in M['ack200'] if x['v']) / 1e6, 'raw max', max(x['raw'] for x in M['ack200'] if x['raw']))
w = [x for x in M['warm_burn8'] if (x['e2e'] or 0) > 10]; print('warm_burn8 >10ms', len(w), 'max idx', max(x['idx'] for x in w))
print('\n5. 首次簽章 ms')
for c in ('cold', 'cold_precrypto'):
    f, o = [], []
    for r in range(30):
        s = [(x['s']['op1'] - x['s']['op0']) / 1e6 for x in M[c] if x['rep'] == r and x['s']]
        f.append(s[0]); o += s[1:]
    print(c, f'首筆 {q(f, .5):.2f}/{max(f):.2f} 其後 {q(o, .5):.2f}/{max(o):.2f}')
w = [x['v'] for x in M['warm'] if x['v']]
print('verify_ns / backend.verify p50', q([v['verify_ns'] for v in w], .5) / 1e6, q([v['op1'] - v['op0'] for v in w], .5) / 1e6)
print('\n6. 產品 benchmark')
for mode in ('plain', 'app_sig'):
    e, n, lost, tail = [], 0, [], []
    with tarfile.open(f'{D}/product_bench.tgz') as t:
        for m in sorted((m for m in t if re.search(mode + r'\.\d+\.csv$', m.name)), key=lambda m: m.name):
            rows = list(csv.DictReader(io.TextIOWrapper(t.extractfile(m)))); v = [int(r['e2e_ns']) / 1e6 for r in rows]
            e += v; n += 1
            if len(rows) != 100: lost.append((m.name[-6:-4], len(rows)))
            if max(v) > 10: tail.append((m.name[-6:-4], max(v)))
    print(mode, n, len(e), ' '.join(f'{q(e, p):.3f}' for p in (.5, .95, .99, 1)), '筆數不足', lost, '>10ms', tail)
h = list(csv.DictReader(open(f'{REPO}/docs/benchmark_app_sig.csv'))); e = [int(r['e2e_ns']) / 1e6 for r in h]; sq = [int(r['sequence']) for r in h]
print('\n7. 歷史 CSV', len(h), 'sequence', min(sq), max(sq), '連續', sorted(sq) == list(range(1, 100)), 'e2e==age', all(r['e2e_ns'] == r['age_ns'] for r in h))
print('p50/95/99/max', *(f'{q(e, p):.3f}' for p in (.5, .95, .99, 1)), '次大', sorted(e)[-2]); print('去前四筆', *(f'{q(e[4:], p):.3f}' for p in (.5, .95, .99, 1)))
print('推算處理時刻', [round(50 * i + e[i], 1) for i in range(7)])
