#!/usr/bin/env python3
"""在容器內依序執行對照實驗。各條件以輪替順序交錯，避免時段漂移只影響單一條件。
用法：run_matrix.py <原始輸出目錄> <重複次數> [條件 ...]
"""
import os
import subprocess
import sys
import time
from pathlib import Path

PROBE = str(Path(__file__).with_name('probe.py'))
# 名稱: (環境變數, CPU burner 數, 限制 CPU 清單)
CONDITIONS = {
    'cold':            ({}, 0, None),
    'cold_nocrypto':   ({'P_NOCRYPTO': '1'}, 0, None),
    'cold_precrypto':  ({'P_PRECRYPTO': '1'}, 0, None),
    'matched':         ({'P_START': 'matched'}, 0, None),
    'warm':            ({'P_START': 'warm', 'P_COUNT': '100'}, 0, None),
    'warm_nocrypto':   ({'P_START': 'warm', 'P_COUNT': '100', 'P_NOCRYPTO': '1'}, 0, None),
    'cold_1cpu':       ({}, 0, '0'),
    'cold_burn8':      ({}, 8, None),
    'warm_1cpu':       ({'P_START': 'warm', 'P_COUNT': '100'}, 0, '0'),
    'warm_burn8':      ({'P_START': 'warm', 'P_COUNT': '100'}, 8, None),
    'inject_cb165':    ({'P_BLOCK_VERIFIER_MS': '165'}, 0, None),
    'inject_spin1500': ({'P_BLOCK_SPIN_MS': '1500'}, 0, None),
    **{f'ann{ms}': ({'FASTRTPS_DEFAULT_PROFILES_FILE': str(Path(__file__).with_name(f'ann{ms}.xml'))}, 0, None)
       for ms in (20, 100, 300)},
    **{f'ack{ms}': ({'FASTRTPS_DEFAULT_PROFILES_FILE': str(Path(__file__).with_name(f'ack{ms}.xml'))}, 0, None)
       for ms in (10, 70, 200)},
}


def one(name, rep, out):
    env_extra, burners, cpus = CONDITIONS[name]
    env = {**os.environ, 'P_COUNT': '40', **env_extra, 'ROS_DOMAIN_ID': str(50 + rep % 40)}
    prefix = ['taskset', '-c', cpus] if cpus else []
    burn = [subprocess.Popen([sys.executable, '-c', 'while True: pass']) for _ in range(burners)]
    procs = {}
    try:
        for role in ('signer', 'verifier', 'runner'):  # 與 bench_app_sig.launch.py 相同順序，不等待
            log = open(out / f'{name}.{rep:02d}.{role}.log', 'w')
            procs[role] = subprocess.Popen(prefix + [sys.executable, PROBE, role, str(out / f'{name}.{rep:02d}.{role}.json')],
                                           env=env, stdout=log, stderr=log)
        rc = procs['runner'].wait(timeout=90)
    finally:
        for role in ('signer', 'verifier'):
            procs[role].terminate()
        for role in ('signer', 'verifier'):
            procs[role].wait(timeout=20)
        for p in burn:
            p.kill()
            p.wait()
    print(f'{time.strftime("%H:%M:%S")} {name} rep={rep} runner_rc={rc}', flush=True)


def main():
    out, reps = Path(sys.argv[1]), int(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    names = sys.argv[3:] or list(CONDITIONS)  # 未指定時跑全部
    for rep in range(reps):
        k = rep % len(names)
        for name in names[k:] + names[:k]:
            one(name, rep, out)


main()
