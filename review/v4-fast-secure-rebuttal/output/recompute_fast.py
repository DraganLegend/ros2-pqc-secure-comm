"""Independent recompute of the fast-channel speed-ups from raw run3 data.
Does NOT use the author's analyze.py. Computes percentiles two ways (numpy linear
type-7 and nearest-rank), per-round ratio reference/fast, geometric mean and a
t-based 95% interval. Also reports loss and line counts.
"""
import json, math, sys
from pathlib import Path
import numpy as np

T95 = {1:12.706,2:4.303,3:3.182,4:2.776,5:2.571,6:2.447,7:2.365,8:2.306,9:2.262}
QS = {'p50':50,'p95':95,'p99':99}

def load(path):
    raw = []
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2:
            raw.append(int(parts[1]))
    arr = np.array(raw, dtype=np.int64)
    good = arr[arr >= 0]
    return len(arr), len(arr) - len(good), np.sort(good)

def pct(sorted_good, q, method):
    if method == 'linear':
        return float(np.percentile(sorted_good, q)) / 1000.0  # ns -> us
    # nearest-rank (author's convention): values[ceil(q/100*n)-1]
    n = len(sorted_good)
    i = min(n-1, math.ceil(q/100.0 * n) - 1)
    return float(sorted_good[i]) / 1000.0

def per_round(root, name, rounds, method):
    out = {k: [] for k in QS}
    losses, counts = [], []
    for r in range(rounds):
        p = Path(root)/f'{name}.{r}.txt'
        if not p.exists():
            continue
        total, lost, g = load(p)
        counts.append(total); losses.append(lost)
        if len(g) == 0:
            continue
        for k, q in QS.items():
            out[k].append(pct(g, q, method))
    return out, losses, counts

def ratio_ci(ref_vals, fast_vals):
    logs = [math.log(a/b) for a, b in zip(ref_vals, fast_vals)]
    n = len(logs)
    m = sum(logs)/n
    if n > 1:
        sd = (sum((x-m)**2 for x in logs)/(n-1))**0.5
        half = T95[min(9, n-1)] * sd / math.sqrt(n)
        return math.exp(m), math.exp(m-half), math.exp(m+half)
    return math.exp(m), math.exp(m), math.exp(m)

def verdict(lo, hi):
    if lo >= 50: return 'PROVEN(>=50)'
    if hi < 50:  return '未達(<50)'
    return 'NOT PROVEN(跨50)'

def run(root, reference, fast_list, rounds, method):
    meta = json.loads((Path(root)/'meta.json').read_text())
    rounds = meta['rounds']
    refd, refloss, refcnt = per_round(root, reference, rounds, method)
    print(f'\n== {root.split("/")[-1]} (ref={reference}, method={method}, rounds={rounds}) ==')
    print(f'   ref loss per round = {refloss}, counts={refcnt}')
    for name in fast_list:
        fd, loss, cnt = per_round(root, name, rounds, method)
        cells = []
        for k in QS:
            if not refd[k] or not fd[k] or len(refd[k]) != len(fd[k]):
                cells.append(f'{k}: n/a'); continue
            g, lo, hi = ratio_ci(refd[k], fd[k])
            cells.append(f'{k} {g:.1f}x[{lo:.1f},{hi:.1f}] {verdict(lo,hi)}')
        p50med = sorted(fd['p50'])[len(fd['p50'])//2] if fd['p50'] else float("nan")
        print(f'  {name:18} p50~{p50med:.1f}us loss={sum(loss)} | ' + ' | '.join(cells))

base = sys.argv[1]
for method in ('linear', 'nearest'):
    run(f'{base}/local', 'existing_cpp',
        ['fast_shm_cpp','spin_shm_cpp','fast_udp_cpp','spin_udp_cpp','fast_shm_py'], 5, method)
    run(f'{base}/irregular', 'existing_cpp',
        ['fast_shm_cpp','spin_shm_cpp','fast_udp_cpp'], 5, method)
    run(f'{base}/tunnels', 'wg_existing_cpp',
        ['ipsec_existing_cpp','wg_fast_cpp','kwg_fast_cpp','kwg_spin_cpp','ipsec_fast_cpp','ipsec_spin_cpp','wire_spin_cpp'], 5, method)
