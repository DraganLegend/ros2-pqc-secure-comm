#!/usr/bin/env python3
"""容器內執行，沿用對方未修改的 run_matrix.launch 與 runner.py。
aa：四組逐段交替，各 6 輪 × 5 段 × 2,000 筆。A_off 與 B_off 是同一版本；C_off 是該版本加 0.3 ms 忙碌等待（已知答案）；A_on 為計時開啟。
cold：不等配對的冷啟動，只改頻率或佇列深度，各 50 次，每次 30 筆。
用法：aa_matrix.py <輸出目錄> aa|cold"""
import os, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, '/src/review/phase3-latency'); import run_matrix as m
out, mode = Path(sys.argv[1]), sys.argv[2]; out.mkdir(parents=True, exist_ok=True)
m.WS.update(A='/ws_A', B='/ws_B', C='/ws_C', new='/ws_A')
def save(name, data, began, load):
    np.savez_compressed(out / f'{name}.partial.npz', **data, meta_began=began, meta_load=load, meta_sigkill=m.state['sigkill'])
    os.replace(out / f'{name}.partial.npz', out / f'{name}.npz')
if mode == 'aa':
    arms = {'A_off': ('A', False), 'B_off': ('B', False), 'C_off': ('C', False), 'A_on': ('A', True)}
    m.OVERHEAD.update(arms); names = list(arms)
    for r in range(6):
        for c in range(5):
            k = (r * 5 + c) % 4; order = names[k:] + names[:k]
            for n in order if (r + c) % 2 == 0 else order[::-1]:
                f = f'{n}.{r}.{c}'
                if (out / f'{f}.npz').exists(): continue
                m.KEYS, m.state['sigkill'] = f'/keys_{n[0]}', 0; t, l = time.time(), os.getloadavg()[0]
                d = m.launch(n, m.new_dir(), warm=100, count=2000, start='matched')
                d['meta_ready'] = bool((d['runner_verified'][90:100] > 0).all()); save(f, d, t, l)
                print(time.strftime('%H:%M:%S'), f, 'lost', int((d['runner_verified'] == 0).sum()), flush=True)
else:
    m.KEYS = '/keys_A'; P = {'R_START': 'product'}; ack = {'FASTRTPS_DEFAULT_PROFILES_FILE': '/src/review/phase3-latency/ack200.xml'}
    arms = {'hz100': P, 'hz20': {**P, 'R_RATE': '20'}, 'hz100_d100': {**P, 'H_DEPTH': '100'}, 'ack200_d100': {**P, **ack, 'H_DEPTH': '100'}}
    m.COLD.update({k: (v, [], 0) for k, v in arms.items()}); names = list(arms)
    for i in range(50):
        for n in names[i % 4:] + names[:i % 4]:
            if (out / f'{n}.{i}.0.npz').exists(): continue
            m.state['sigkill'] = 0; t, l = time.time(), os.getloadavg()[0]
            save(f'{n}.{i}.0', m.launch(n, m.new_dir(), warm=30, count=0, start='matched'), t, l)
        print(time.strftime('%H:%M:%S'), 'cold', i, flush=True)
print('DONE', mode, flush=True)
