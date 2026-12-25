#!/usr/bin/env python3
"""小型控制訊息（Twist）的延遲與 CPU 用量，用工作區內未修改的 pqcf_bench。先 source 工作區；netns 情況需要 root。

同機：plain_local、sros2_local、command_local
兩台模擬主機（network namespace）：plain、classical、vpn（一般 topic）、classical_command、vpn_command（控制命令通道）

small.py OUTPUT --cases plain classical vpn vpn_command --rounds 5 --count 10000 --rate 100 [--netem "delay 1ms 0.2ms"]
只重算：small.py OUTPUT --report
"""
import argparse
import json
import subprocess
import time
from pathlib import Path

import numpy as np

import netlab

T = {2: 12.71, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262}
NETWORK = {'plain_local': 'plain_local', 'sros2_local': 'local', 'command_local': 'local', 'plain': 'plain', 'classical': 'classical',
           'vpn': 'vpn', 'classical_command': 'classical', 'vpn_command': 'vpn'}


def one(out, name, case, env, vpn, a):
    log = lambda side: (out / f'{name}.{side}.log').open('w')
    local = case.endswith('_local')
    sender, receiver = ('', '') if local else ('station', 'robot')
    total = (a.count + 100) / a.rate
    common = {'SEND_TOPIC': '/compat/cmd', 'RECV_TOPIC': '/compat/cmd', 'LIMIT_S': str(int(total + 30))}
    recv = subprocess.Popen([*netlab.on(receiver), a.bench, 'recv', 'topic', str(a.count), str(out / f'{name}.txt')],
                            env={**env[receiver], **common}, stdout=subprocess.DEVNULL, stderr=log('recv'))
    time.sleep(0.5)
    start = time.monotonic()
    send = subprocess.Popen([*netlab.on(sender), a.bench, 'send', 'topic', str(a.rate), str(a.count)], env={**env[sender], **common},
                            stdout=subprocess.DEVNULL, stderr=log('send'))
    # The sender waits 3 s, then sends for `total` seconds. Sample only in between.
    pids = {'send': send.pid, 'recv': recv.pid, **{f'vpn{i}': p for i, p in enumerate(vpn if 'vpn' in case else [])}}
    time.sleep(max(0, start + 3 + 100 / a.rate + 1 - time.monotonic()))
    before, busy0, t0 = {k: netlab.cpu_seconds(p) for k, p in pids.items()}, netlab.machine_busy(), time.monotonic()
    time.sleep(max(1, start + 3 + total - 0.5 - time.monotonic()))
    after, busy1, t1 = {k: netlab.cpu_seconds(p) for k, p in pids.items()}, netlab.machine_busy(), time.monotonic()
    if send.wait(60) or recv.wait(60):
        raise SystemExit(f'{name}: send {send.returncode}, recv {recv.returncode}: ' + (out / f'{name}.send.log').read_text()[-800:])
    cpu = {k: 100 * (after[k] - before[k]) / (t1 - t0) for k in pids}
    return {'send': cpu['send'], 'recv': cpu['recv'], 'vpn': sum(v for k, v in cpu.items() if k.startswith('vpn')),
            'machine': 100 * (busy1[0] - busy0[0]) / (t1 - t0)}


def difference(d, digits):
    half = T.get(len(d), 2.0) * d.std(ddof=1) / np.sqrt(len(d)) if len(d) > 1 else float('nan')
    low, high = d.mean() - half, d.mean() + half
    return f'{d.mean():+.{digits}f} [{low:+.{digits}f}, {high:+.{digits}f}] ' + ('PROVEN' if low * high > 0 else 'NOT PROVEN')


def report(out):
    meta = json.loads((out / 'meta.json').read_text())
    done, cases = meta['done'], meta['cases']
    rounds = [r for r in range(meta['rounds']) if all(f'{c}.{r}' in done for c in cases)]
    print(f"### Twist，{meta['rate']:g} Hz，{len(rounds)} 輪 x {meta['count']} 筆" + (f"，netem {meta['netem']}" if meta['netem'] else '') + '\n')
    print('各輪最小–最大。延遲單位 µs；CPU 為單一核心的百分比，只計穩定送出期間。\n')
    print('| 設定 | p50 | p95 | p99 | 最大 | 沒收到 | 發送端 CPU | 接收端 CPU | VPN CPU（兩端合計） | 整台機器 CPU |\n|---|---|---|---|---|---|---|---|---|---|')
    q = {}
    for c in cases:
        table, lost = [], 0
        for r in rounds:
            v = np.loadtxt(out / f'{c}.{r}.txt', usecols=1)
            good, d = v[v > 0] / 1e3, done[f'{c}.{r}']
            lost += int((v <= 0).sum())
            table.append([*(np.percentile(good, p) for p in (50, 95, 99, 100)), d['send'], d['recv'], d['vpn'], d['machine']])
        q[c] = t = np.array(table)
        cell = lambda i, n: f'{t[:, i].min():.{n}f}–{t[:, i].max():.{n}f}'
        print(f'| {c} | ' + ' | '.join(cell(i, 0) for i in range(4)) + f' | {lost} | ' + ' | '.join(cell(i, 1) for i in range(4, 8)) + ' |')
    if len(rounds) > 1:
        print('\n配對差與 95% 區間（延遲 µs；CPU 百分點）：\n\n| 比較 | p50 | p95 | p99 | 發送端 CPU | 接收端 CPU |\n|---|---|---|---|---|---|')
        for c in cases[1:]:
            d = q[c] - q[cases[0]]
            print(f'| {cases[0]} → {c} | ' + ' | '.join(difference(d[:, i], n) for i, n in ((0, 0), (1, 0), (2, 0), (4, 2), (5, 2))) + ' |')
    print()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('out', type=Path)
    p.add_argument('--bench', default='/ros2_ws/install/ros2_pqc_fast/lib/ros2_pqc_fast/pqcf_bench')
    p.add_argument('--cases', nargs='+', choices=NETWORK, default=['plain', 'classical', 'vpn', 'classical_command', 'vpn_command'])
    p.add_argument('--rounds', type=int, default=5)
    p.add_argument('--count', type=int, default=10000)
    p.add_argument('--rate', type=float, default=100)
    p.add_argument('--netem', default='')
    p.add_argument('--report', action='store_true')
    a = p.parse_args()
    if not a.report:
        a.out.mkdir(parents=True, exist_ok=True)
        a.out = a.out.resolve()
        meta = {k: getattr(a, k) for k in ('cases', 'rounds', 'count', 'rate', 'netem')}
        meta['done'] = {}
        vpn = netlab.up('vpn' in ' '.join(a.cases), a.netem) if any(not c.endswith('_local') for c in a.cases) else []
        try:
            envs = {c: netlab.fleet(a.out / 'hosts' / c, NETWORK[c], '/compat/cmd' if 'command' in c else '') for c in a.cases}
            for r in range(a.rounds):
                for case in a.cases if r % 2 == 0 else a.cases[::-1]:
                    meta['done'][f'{case}.{r}'] = one(a.out, f'{case}.{r}', case, envs[case], vpn, a)
                    netlab.save(a.out / 'meta.json', meta)
        finally:
            if any(not c.endswith('_local') for c in a.cases):
                netlab.down()
    report(a.out)


if __name__ == '__main__':
    main()
