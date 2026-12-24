#!/usr/bin/env python3
"""同一對未修改的 C++ 節點（pqcf_bench 的一般 topic 模式）在四種設定下的單程延遲，同一台主機、交替執行。

  plain    rmw_fastrtps_cpp，沒有保護
  secured  pqc_fleet secure：一般 topic，走 DDS Security
  shim     同上，但這台主機有控制命令，所以改用 rmw_pqc_cpp；量的仍是一般 topic
  command  控制命令 topic，走 ros2_pqc_fast

用法（先 source 工作區）：latency.py OUTPUT [--rounds 5] [--count 10000] [--rate 100]；只重算：latency.py OUTPUT --report
"""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

import numpy as np

CASES = ('plain', 'secured', 'shim', 'command')


def environments(out: Path) -> dict:
    clean = {k: v for k, v in os.environ.items() if not k.startswith(('ROS_SECURITY', 'ROS2_PQC', 'RMW_', 'FASTRTPS'))}
    clean.update(ROS_DOMAIN_ID='9', ROS_LOCALHOST_ONLY='1')
    made = {'plain': {**clean, 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'}}
    for name, extra in (('secured', []), ('shim', ['--command', '/other', '--dds-only', '/bench']), ('command', ['--command', '/bench'])):
        root = out / 'hosts' / name
        if not root.exists():
            subprocess.run(['pqc_fleet', '--dir', root, 'secure', '--name', 'robot_1', '--domain', '9', *extra], check=True,
                           env=clean, stdout=subprocess.DEVNULL)
        made[name] = {**clean, **dict(re.findall(r'^export (\w+)="(.*)"$', (root / 'current/env').read_text(), re.M))}
    return {k: {**v, 'SEND_TOPIC': '/bench', 'RECV_TOPIC': '/bench'} for k, v in made.items()}


def measure(out, binary, env, name, args):
    limit = str(int(args.count / args.rate + 30))
    recv = subprocess.Popen([binary, 'recv', 'topic', str(args.count), out / f'{name}.txt'], env={**env, 'LIMIT_S': limit},
                            stdout=subprocess.DEVNULL, stderr=(out / f'{name}.recv.log').open('w'))
    subprocess.run([binary, 'send', 'topic', str(args.rate), str(args.count)], env=env, check=True,
                   stdout=subprocess.DEVNULL, stderr=(out / f'{name}.send.log').open('w'))
    recv.wait(60)


def load(path):
    values = np.loadtxt(path, usecols=1)
    return values[values > 0] / 1e3, int((values <= 0).sum())


def report(out):
    meta = json.loads((out / 'meta.json').read_text())
    table = {c: [load(out / f'{c}.{r}.txt') for r in range(meta['rounds'])] for c in CASES}
    print(f"{meta['rounds']} 輪，每輪每種 {meta['count']} 筆，{meta['rate']} Hz；µs，各輪的最小–最大\n")
    print('| 設定 | p50 | p95 | p99 | 最大 | 沒收到 |\n|---|---|---|---|---|---|')
    q = {c: np.array([[np.percentile(v, p) for p in (50, 95, 99, 100)] for v, _ in table[c]]) for c in CASES}
    for c in CASES:
        print(f'| {c} | ' + ' | '.join(f'{a:.0f}–{b:.0f}' for a, b in zip(q[c].min(0), q[c].max(0))) + f' | {sum(n for _, n in table[c])} |')
    t = {2: 12.71, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571}.get(meta['rounds'], 2.0)
    print('\n配對差（µs）與 95% 區間：\n\n| 比較 | p50 | p95 | p99 |\n|---|---|---|---|')
    for a, b in (('plain', 'secured'), ('secured', 'shim'), ('plain', 'command'), ('secured', 'command')):
        d = q[b][:, :3] - q[a][:, :3]
        half = t * d.std(0, ddof=1) / np.sqrt(len(d)) if len(d) > 1 else np.full(3, np.nan)
        print(f'| {a} → {b} | ' + ' | '.join(f'{m:+.0f} [{m - h:+.0f}, {m + h:+.0f}]' for m, h in zip(d.mean(0), half)) + ' |')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('out', type=Path)
    p.add_argument('--rounds', type=int, default=5)
    p.add_argument('--count', type=int, default=10000)
    p.add_argument('--rate', type=float, default=100)
    p.add_argument('--report', action='store_true')
    args = p.parse_args()
    if not args.report:
        args.out.mkdir(parents=True, exist_ok=True)
        prefix = subprocess.run(['ros2', 'pkg', 'prefix', 'ros2_pqc_fast'], check=True, capture_output=True, text=True,
                                env={**os.environ, 'ROS_SECURITY_ENABLE': 'false'}).stdout.strip()
        envs = environments(args.out)
        (args.out / 'meta.json').write_text(json.dumps({k: getattr(args, k) for k in ('rounds', 'count', 'rate')}))
        for r in range(args.rounds):
            for case in CASES if r % 2 == 0 else CASES[::-1]:
                measure(args.out, f'{prefix}/lib/ros2_pqc_fast/pqcf_bench', envs[case], f'{case}.{r}', args)
    report(args.out)


main()
