#!/usr/bin/env python3
"""修正前（A）與修正後（B）交替量測。只直接執行產品的執行檔，不經 node_host.py。

用法：ab_matrix.py <結果目錄> [--rounds 6] [--chunks 5] [--count 10000] [--timing off|on|both]
每輪每版 count 筆，拆成 chunks 段；每段都重新啟動節點、先送 100 筆暖機（不計入），
順序為 AB、BA、AB……，讓主機速度的緩慢變化平均落在兩版。已有結果檔的段落會跳過，可續跑。
"""
import argparse
import os
import shutil
import time
from pathlib import Path

import numpy as np

import run_matrix as m

READY = 10  # 暖機最後 10 筆都必須走完整條路徑，否則這一段標為「未就緒」


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('out', type=Path)
    parser.add_argument('--rounds', type=int, default=6)
    parser.add_argument('--chunks', type=int, default=5)
    parser.add_argument('--count', type=int, default=10000)
    parser.add_argument('--timing', choices=['off', 'on', 'both'], default='both')
    args = parser.parse_args()
    if args.count % args.chunks:
        raise SystemExit('--count 必須能被 --chunks 整除')
    args.out.mkdir(parents=True, exist_ok=True)
    m.WS.update(A='/ws_A', B='/ws_B')
    for version in 'AB':
        m.OVERHEAD.update({f'{version}_off': (version, False), f'{version}_on': (version, True)})
    settings = ['off', 'on'] if args.timing == 'both' else [args.timing]
    for r in range(args.rounds):
        for setting in settings if r % 2 == 0 else settings[::-1]:
            for c in range(args.chunks):
                for version in 'AB' if (r + c) % 2 == 0 else 'BA':
                    target = args.out / f'{version}_{setting}.{r}.{c}.npz'
                    if target.exists():
                        continue
                    if shutil.disk_usage('/dev/shm').free < 100_000_000:
                        raise SystemExit('/dev/shm 不足 100 MB；請換一個新容器，再以同一命令續跑')
                    m.KEYS, m.state['sigkill'] = f'/keys_{version}', 0
                    began, load = time.time(), os.getloadavg()[0]
                    data = m.launch(f'{version}_{setting}', m.new_dir(), warm=m.WARM, count=args.count // args.chunks, start='matched')
                    ready = bool((data['runner_verified'][m.WARM - READY:m.WARM] > 0).all())
                    data.update(meta_began=began, meta_load=load, meta_sigkill=m.state['sigkill'], meta_ready=ready)
                    partial = target.with_suffix('.partial.npz')
                    np.savez_compressed(partial, **data)
                    os.replace(partial, target)
                    print(f'{time.strftime("%H:%M:%S")} {target.stem} {time.time() - began:.0f}s 就緒={ready} '
                          f'遺失={int((data["runner_verified"] == 0).sum())} sigkill={m.state["sigkill"]}', flush=True)
    print('AB DONE', flush=True)


main()
