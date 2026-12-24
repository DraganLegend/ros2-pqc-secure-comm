#!/usr/bin/env python3
"""修正前（A）與修正後（B）交替量測。只直接執行產品的執行檔，不經 node_host.py。

用法：ab_matrix.py <結果目錄> [--mode stable|cold|both] [--rounds 6] [--chunks 5] [--count 10000] [--timing off|on|both] [--starts 100]

stable（穩定期）：每輪每版 count 筆，拆成 chunks 段；每段都重新啟動節點、先送 100 筆暖機（不計入），
順序為 AB、BA、AB……，讓主機速度的緩慢變化平均落在兩版。已有結果檔的段落會跳過，可續跑。

cold（啟動期）：每輪每版冷啟動 starts 次，每次從第 0 筆起送 100 筆，不等配對，計時關閉。A、B 逐次交替，
先後順序每次對調。一輪的兩版一起存檔；中斷時整輪重做。

--sros2：A、B 是同一份安裝，A 不啟用、B 啟用 SROS2，其餘相同。見 sros2_ab.py。
"""
import argparse
import os
import shutil
import time
from pathlib import Path

import numpy as np

import run_matrix as m
import sros2_ab

KEYS = {'A': '/keys_A', 'B': '/keys_B'}
READY = 10  # 暖機最後 10 筆都必須走完整條路徑，否則這一段標為「未就緒」


def save(target, data):
    partial = target.with_suffix('.partial.npz')
    np.savez_compressed(partial, **data)
    os.replace(partial, target)


def cold_round(out, r, starts):
    targets = {v: out / f'{v}_cold.{r}.npz' for v in 'AB'}
    if all(t.exists() for t in targets.values()):
        return
    began, load, m.state['sigkill'] = time.time(), os.getloadavg()[0], 0
    keep = ('runner_sent0', 'runner_verified', 'runner_duplicates')
    rows = {v: {k: [] for k in (*keep, 'non_ok', 'clock_state_files')} for v in 'AB'}
    for i in range(starts):
        if shutil.disk_usage('/dev/shm').free < 100_000_000:
            raise SystemExit('/dev/shm 不足 100 MB；請換一個新容器，再以同一命令續跑')
        for version in 'AB' if (r + i) % 2 == 0 else 'BA':
            m.KEYS = KEYS[version]
            data = m.launch(f'{version}_cold', m.new_dir(), warm=m.WARM, count=0, start='product')
            rows[version]['clock_state_files'].append(int(data['clock_state_files']))
            for k in keep:
                rows[version][k].append(data[k])
            rows[version]['non_ok'].append(int((data['runner_events'][:, 2] != 0).sum()))
    for version, target in targets.items():  # 每列一次啟動
        save(target, {**{k: np.array(v) for k, v in rows[version].items()}, 'meta_began': began, 'meta_load': load,
                      'meta_sigkill': m.state['sigkill']})
        lost = int((np.array(rows[version]['runner_verified']) == 0).sum())
        print(f'{time.strftime("%H:%M:%S")} {target.stem} {starts} 次啟動 遺失={lost} sigkill={m.state["sigkill"]} 有狀態檔={sum(rows[version]["clock_state_files"])}', flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('out', type=Path)
    parser.add_argument('--mode', choices=['stable', 'cold', 'both'], default='both')
    parser.add_argument('--starts', type=int, default=100)
    parser.add_argument('--rounds', type=int, default=6)
    parser.add_argument('--chunks', type=int, default=5)
    parser.add_argument('--count', type=int, default=10000)
    parser.add_argument('--timing', choices=['off', 'on', 'both'], default='both')
    parser.add_argument('--sros2', action='store_true')
    args = parser.parse_args()
    if args.count % args.chunks:
        raise SystemExit('--count 必須能被 --chunks 整除')
    args.out.mkdir(parents=True, exist_ok=True)
    m.WS.update(A='/ws_A', B='/ws_A' if args.sros2 else '/ws_B')
    if args.sros2:
        KEYS['B'] = KEYS['A']
        sros2_ab.configure(m)
    for version in 'AB':
        m.OVERHEAD.update({f'{version}_off': (version, False), f'{version}_on': (version, True)})
    settings = ['off', 'on'] if args.timing == 'both' else [args.timing]
    if args.mode != 'stable':
        for version in 'AB':
            m.OVERHEAD[f'{version}_cold'] = (version, False)
        for r in range(args.rounds):
            cold_round(args.out, r, args.starts)
    for r in range(args.rounds if args.mode != 'cold' else 0):
        for setting in settings if r % 2 == 0 else settings[::-1]:
            for c in range(args.chunks):
                for version in 'AB' if (r + c) % 2 == 0 else 'BA':
                    target = args.out / f'{version}_{setting}.{r}.{c}.npz'
                    if target.exists():
                        continue
                    if shutil.disk_usage('/dev/shm').free < 100_000_000:
                        raise SystemExit('/dev/shm 不足 100 MB；請換一個新容器，再以同一命令續跑')
                    m.KEYS, m.state['sigkill'] = KEYS[version], 0
                    began, load = time.time(), os.getloadavg()[0]
                    data = m.launch(f'{version}_{setting}', m.new_dir(), warm=m.WARM, count=args.count // args.chunks, start='matched')
                    ready = bool((data['runner_verified'][m.WARM - READY:m.WARM] > 0).all())
                    data.update(meta_began=began, meta_load=load, meta_sigkill=m.state['sigkill'], meta_ready=ready)
                    save(target, data)
                    print(f'{time.strftime("%H:%M:%S")} {target.stem} {time.time() - began:.0f}s 就緒={ready} '
                          f'遺失={int((data["runner_verified"] == 0).sum())} sigkill={m.state["sigkill"]} 狀態檔={int(data["clock_state_files"])}', flush=True)
    print('AB DONE', flush=True)


main()
