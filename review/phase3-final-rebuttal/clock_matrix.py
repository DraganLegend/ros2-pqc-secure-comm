"""用法：clock_matrix.py <結果目錄> <輪數> <每次筆數>。可續跑。"""
import sys
from pathlib import Path

import numpy as np

import run_matrix as m

out, rounds, count = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
MODES = ['off', 'auto', 'mix']
for mode in MODES:
    m.STABLE[mode] = ({'H_CLOCK': mode, 'R_RATE': repr(1000 / 10.01)}, [], 0)
for r in range(rounds):
    for mode in (MODES[r % 3:] + MODES[:r % 3])[::1 if r % 2 == 0 else -1]:
        target = out / f'{mode}.{r}.npz'
        if target.exists():
            continue
        m.state['sigkill'] = 0
        d = m.run_stable(mode, count)
        partial = target.with_suffix('.partial.npz')
        np.savez_compressed(partial, **d, meta_sigkill=m.state['sigkill'])
        partial.rename(target)
        print(target.stem, '遺失', int((d['runner_verified'] == 0).sum()), '非OK', int((d['runner_events'][:, 2] != 0).sum()),
              '狀態檔', int(d['clock_state_files']), '每秒檢查', len(d['verifier_ticks']), '寫檔', len(d['verifier_writes']), flush=True)
print('CLOCK DONE', flush=True)
