"""容器內執行，沿用對方未修改的 run_matrix.launch 與 runner.py。用法：matrix.py <輸出目錄> cold|log|mix <次數>"""
import os, re, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, '/p3'); import run_matrix as m
out, mode, n = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]); out.mkdir(parents=True, exist_ok=True)
ARMS = {'cold': ['A', 'C', 'B', 'B_nowait'], 'log': ['C', 'B', 'B_nolog'], 'mix': ['B_mix']}[mode]
for a in ARMS: m.WS[a] = f'/ws_{a}'; m.OVERHEAD[a] = (a, mode == 'mix')
m.KEYS = '/keys'
for i in range(n):
    k = i % len(ARMS); order = ARMS[k:] + ARMS[:k]
    for arm in order if (i // len(ARMS)) % 2 == 0 else order[::-1]:
        work = m.new_dir(); d = m.launch(arm, work, warm=100, count=int(os.environ.get('MIX', 10000)) if mode == 'mix' else 0, start='matched' if mode == 'mix' else 'product')
        log = (work / 'log.txt').read_text()
        for r in ('signer', 'verifier'): d[f'ready_{r}'] = int(re.search(rf'READY {r} (\d+)', log)[1])
        d['meta_sigkill'] = m.state['sigkill']; m.state['sigkill'] = 0; np.savez_compressed(out / f'{arm}.{i:03d}.npz', **d)
    if mode == 'mix' or i % 10 == 9: print(time.strftime('%H:%M:%S'), mode, i, flush=True)
print('DONE', mode, flush=True)
