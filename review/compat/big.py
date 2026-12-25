#!/usr/bin/env python3
"""大訊息開關保護的 A/B：同一對 C++ 節點、同一台主機、交替執行。先 source 工作區並建置 bench/。

  plain          同機，rmw_fastrtps_cpp，沒有保護
  secured        同機，pqc_fleet secure 產生的設定（SROS2，Enforce）
  net_plain      兩台模擬主機（network namespace），沒有保護。機器人送、操作站收；需要 root
  net_classical  同上，SROS2
  net_vpn        同上，SROS2 再加 wireguard-go

big.py OUTPUT --bench PATH/big_bench --type image --width 640 --height 480 --rate 30 --qos best_effort --rounds 5 --count 10000
--rate 0：同時最多 4 則在途，盡量快，量吞吐量。只重算：big.py OUTPUT --report
"""
import argparse
import json
import subprocess
from pathlib import Path

import numpy as np

import netlab

KIND = {'plain': 'plain_local', 'secured': 'local', 'net_plain': 'plain', 'net_classical': 'classical', 'net_vpn': 'vpn'}
T = {2: 12.71, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262}


def one(out: Path, name: str, envs: dict, a) -> dict:
    seconds = a.count / a.rate if a.rate else a.count / 20
    common = {'LIMIT_S': str(int(seconds + 60)), 'WINDOW': str(a.window), 'ACK': '0' if a.rate else '1'}
    sender, receiver = ('robot', 'station') if 'robot' in envs else ('', '')
    recv = subprocess.Popen([*netlab.on(receiver), a.bench, 'recv', a.type, str(a.count), a.qos, str(out / f'{name}.txt')],
                            env={**envs[receiver], **common}, text=True,
                            stdout=subprocess.PIPE, stderr=(out / f'{name}.recv.log').open('w'))
    send = subprocess.run([*netlab.on(sender), a.bench, 'send', a.type, str(a.width), str(a.height), str(a.rate), str(a.count), a.qos],
                          env={**envs[sender], **common}, text=True, stdout=subprocess.PIPE, stderr=(out / f'{name}.send.log').open('w'))
    text, _ = recv.communicate(timeout=seconds + 120)
    if send.returncode or recv.returncode:
        raise SystemExit(f'{name}: send {send.returncode}, recv {recv.returncode}\n' + (out / f'{name}.send.log').read_text())
    return {'send': json.loads(send.stdout), 'recv': json.loads(text)}


def difference(d, digits):
    half = T.get(len(d), 2.0) * d.std(ddof=1) / np.sqrt(len(d)) if len(d) > 1 else float('nan')
    low, high = d.mean() - half, d.mean() + half
    proven = 'PROVEN' if low * high > 0 else 'NOT PROVEN'
    return f'{d.mean():+.{digits}f} [{low:+.{digits}f}, {high:+.{digits}f}] {proven}'


def report(out: Path):
    meta = json.loads((out / 'meta.json').read_text())
    size = meta['width'] * meta['height'] * (3 if meta['type'] == 'image' else 32)
    done = meta['done']
    rounds = [r for r in range(meta['rounds']) if all(f'{c}.{r}' in done for c in meta['cases'])]
    print(f"### {meta['type']} {meta['width']}x{meta['height']}，{size:,} bytes，"
          f"{'最快速度（窗口 %d）' % meta['window'] if not meta['rate'] else '%g Hz' % meta['rate']}，{meta['qos']}，"
          f"{len(rounds)} 輪 x {meta['count']} 筆\n")
    rows = {}
    for c in meta['cases']:
        table = []
        for r in rounds:
            v = np.loadtxt(out / f'{c}.{r}.txt', ndmin=1)
            got, d = v[v >= 0] / 1e6, done[f'{c}.{r}']
            q = [np.percentile(got, p) for p in (50, 95, 99, 100)] if len(got) else [np.nan] * 4
            table.append([*q, 100 * (len(v) - len(got)) / len(v), d['recv']['bytes'] / d['recv']['wall_s'] / 1e6 if d['recv']['wall_s'] else 0,
                          len(got) / d['recv']['wall_s'] if d['recv']['wall_s'] else 0,
                          100 * d['send']['cpu_s'] / d['send']['wall_s'], 100 * d['recv']['cpu_s'] / max(d['recv']['wall_s'], 1e-9),
                          d['send']['publish_p50_us'] / 1e3, d['send']['late']])
        rows[c] = np.array(table)
    names = [('p50 ms', 2), ('p95 ms', 2), ('p99 ms', 2), ('最大 ms', 1), ('遺失 %', 2), ('MB/s', 0), ('則/s', 1), ('發送端 CPU %', 1),
             ('接收端 CPU %', 1), ('publish() p50 ms', 2), ('趕不上週期的次數', 0)]
    head = list(rows)
    print('| 指標 | ' + ' | '.join(f'{c}（各輪最小–最大）' for c in head) + ''.join(f' | {head[0]} → {c}，配對差 [95% 區間]' for c in head[1:]) + ' |')
    print('|---|' + '---|' * (2 * len(head) - 1))
    for i, (name, digits) in enumerate(names):
        cells = [f'{rows[c][:, i].min():.{digits}f}–{rows[c][:, i].max():.{digits}f}' for c in head]
        for c in head[1:]:
            cells.append(difference(rows[c][:, i] - rows[head[0]][:, i], digits) if len(rounds) > 1 else '只有一輪')
        print(f'| {name} | ' + ' | '.join(cells) + ' |')
    bad = {k: (d['recv']['damaged'], d['recv']['twice']) for k, d in done.items() if d['recv']['damaged'] or d['recv']['twice']}
    print(f"\n內容損壞或重複的訊息：{bad or '0'}\n")


def main():
    p = argparse.ArgumentParser()
    p.add_argument('out', type=Path)
    p.add_argument('--bench', default='big_bench')
    p.add_argument('--type', choices=('image', 'cloud'), default='image')
    p.add_argument('--width', type=int, default=640)
    p.add_argument('--height', type=int, default=480)
    p.add_argument('--rate', type=float, default=30)
    p.add_argument('--qos', choices=('reliable', 'best_effort'), default='best_effort')
    p.add_argument('--rounds', type=int, default=5)
    p.add_argument('--count', type=int, default=10000)
    p.add_argument('--window', type=int, default=4)
    p.add_argument('--cases', nargs='+', choices=KIND, default=['plain', 'secured'])
    p.add_argument('--netem', default='', help='例如 "delay 1ms 0.2ms"')
    p.add_argument('--report', action='store_true')
    a = p.parse_args()
    if not a.report:
        a.out.mkdir(parents=True, exist_ok=True)
        a.out = a.out.resolve()
        meta = {k: getattr(a, k) for k in ('type', 'width', 'height', 'rate', 'qos', 'rounds', 'count', 'window', 'cases', 'netem')}
        meta['done'] = {}
        across = any(c.startswith('net_') for c in a.cases)
        if across:
            netlab.up('net_vpn' in a.cases, a.netem)
        try:
            envs = {c: netlab.fleet(a.out / 'hosts' / c, KIND[c]) for c in a.cases}
            for r in range(a.rounds):
                for case in a.cases if r % 2 == 0 else a.cases[::-1]:
                    meta['done'][f'{case}.{r}'] = one(a.out, f'{case}.{r}', envs[case], a)
                    netlab.save(a.out / 'meta.json', meta)
        finally:
            if across:
                netlab.down()
    report(a.out)


if __name__ == '__main__':
    main()
