#!/usr/bin/env python3
"""合併 probe 輸出，產生 messages CSV 與統計。只用標準函式庫。
用法：analyze.py <含 *.json 的目錄> [messages.csv 輸出路徑]
"""
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

# 相鄰且不重疊的分段，總和等於 e2e_verified（runner publish → runner 收到 /cmd_vel/verified）
SEGS = ['raw_dds', 'sig_wait', 'sig_pre', 'sign', 'sig_pub', 'signed_dds', 'ver_wait', 'ver_pre', 'verify', 'ver_post', 'verified_ret']


def pct(values, p):
    v = sorted(values)
    k = (len(v) - 1) * p
    i = int(k)
    return v[i] + (k - i) * (v[min(i + 1, len(v) - 1)] - v[i])


def load_run(base):
    d = {r: json.load(open(f'{base}.{r}.json')) for r in ('signer', 'verifier', 'runner')}
    # REALTIME → mono，用該行程自己記錄的偏移
    off = {r: d[r]['off0'] for r in d}
    sig = {m['idx']: m for m in d['signer']['msgs'] if 'pub0' in m}
    ver = {m['idx']: m for m in d['verifier']['msgs']}
    run = d['runner']
    rows = []
    for idx, (t0, matched) in ((int(k), v) for k, v in run['sent'].items()):
        if idx >= 1_000_000:
            continue
        s, v = sig.get(idx), ver.get(idx)
        t_ver = run['verified'].get(str(idx))
        t_ev = run['events'].get(str(s['seq'])) if s else None
        row = {'idx': idx, 'seq': s['seq'] if s else '', 't_send': t0, 'raw_matched': matched,
               'lost_at': 'raw' if not s else 'signed' if not v else 'event' if t_ev is None else '',
               'verified_lost': int(bool(v) and v.get('code') == 0 and t_ver is None),
               'code': v.get('code', '') if v else ''}
        if s:
            row.update(signed_matched=s['pub_matched'], sign=s['op1'] - s['op0'], t_signed=s['pub0'])
        if v:
            row.update(age=v['age_ns'], verify_ns=v['verify_ns'], verify=v['op1'] - v['op0'] if 'op0' in v else '',
                       t_ver_rcv=v['rcv'] - off['verifier'], t_ver_cb=v['cb0'])
        if s and v and t_ver and 'pub0' in v:
            srcv, vrcv = s['rcv'] - off['signer'], v['rcv'] - off['verifier']
            row.update(e2e_verified=t_ver - t0, raw_dds=srcv - t0, sig_wait=s['cb0'] - srcv, sig_pre=s['op0'] - s['cb0'],
                       sig_pub=s['pub0'] - s['op1'], signed_dds=vrcv - s['pub0'], ver_wait=v['cb0'] - vrcv,
                       ver_pre=v['op0'] - v['cb0'], ver_post=v['pub0'] - v['op1'], verified_ret=t_ver - v['pub0'])
        rows.append(row)
    return rows


def main():
    src = Path(sys.argv[1])
    data = defaultdict(list)
    for f in sorted(src.glob('*.runner.json')):
        name, rep, *_ = f.name.split('.')
        for row in load_run(str(f)[:-len('.runner.json')]):
            data[name].append({'cond': name, 'rep': int(rep), **row})
    if len(sys.argv) > 2:
        fields = ['cond', 'rep', 'idx', 'seq', 'code', 'lost_at', 'verified_lost', 'raw_matched', 'signed_matched',
                  'age', 'verify_ns', 'e2e_verified'] + SEGS + ['t_send', 't_signed', 't_ver_rcv', 't_ver_cb']
        with open(sys.argv[2], 'w', newline='') as h:
            w = csv.DictWriter(h, fieldnames=fields, extrasaction='ignore')
            w.writeheader()
            for rows in data.values():
                w.writerows(rows)

    ms = lambda ns: f'{ns / 1e6:.3f}'
    print('A. 每條件總覽（ms）。e2e = runner publish 到 runner 收到 /cmd_vel/verified；age = 產品的 age_ns')
    print('| 條件 | runs | 送出 | e2e n | p50 | p95 | p99 | max | age p50 | age p99 | age max | 遺失 raw/signed/event | 非 OK |')
    print('|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|')
    for name, rows in data.items():
        e = [r['e2e_verified'] for r in rows if 'e2e_verified' in r]
        a = [r['age'] for r in rows if 'age' in r and r['code'] == 0]
        lost = Counter(r['lost_at'] for r in rows)
        bad = sum(1 for r in rows if r['code'] not in ('', 0))
        cells = [name, len({r['rep'] for r in rows}), len(rows), len(e)] + [ms(pct(e, p)) for p in (.5, .95, .99, 1)] + \
                [ms(pct(a, p)) for p in (.5, .99, 1)] + [f"{lost['raw']}/{lost['signed']}/{lost['event']}", bad]
        print('| ' + ' | '.join(map(str, cells)) + ' |')

    print('\nB. 分段 p50 / p99 / max（ms）')
    print('| 條件 | ' + ' | '.join(SEGS) + ' |')
    print('|---|' + '--:|' * len(SEGS))
    for name, rows in data.items():
        ok = [r for r in rows if 'e2e_verified' in r]
        print(f'| {name} | ' + ' | '.join('/'.join(f'{pct([r[s] for r in ok], p) / 1e6:.2f}' for p in (.5, .99, 1)) for s in SEGS) + ' |')

    print('\nC. 長尾歸因（e2e > 10 ms，以佔比最大的分段分類）')
    for name, rows in data.items():
        tail = [r for r in rows if r.get('e2e_verified', 0) > 10e6]
        dom = Counter(max(SEGS, key=lambda s: r[s]) for r in tail)
        print(f'{name}: 長尾 {len(tail)} 筆，出現在 {len({r["rep"] for r in tail})}/{len({r["rep"] for r in rows})} 次執行；'
              f'最大 idx={max((r["idx"] for r in tail), default="-")}；主因分段 {dict(dom)}；'
              f'首筆即 matched：{sum(1 for r in tail if r["idx"] == 0 and r["signed_matched"] >= 1)}')

    print('\nC2. 產品看得到的長尾（age > 10 ms）。階梯 = 同一 run 有 2 筆以上，且 verifier 開始處理的時間全距 < 10 ms（與歷史 CSV 同型）')
    for name, rows in data.items():
        byrep = defaultdict(list)
        for r in rows:
            if r.get('age', 0) > 10e6:
                byrep[r['rep']].append(r)
        multi = [v for v in byrep.values() if len(v) > 1]
        span = lambda v, k: max(r[k] for r in v) - min(r[k] for r in v)
        print(f'{name}: age 長尾出現在 {len(byrep)}/{len({r["rep"] for r in rows})} 次執行，共 {sum(map(len, byrep.values()))} 筆；'
              f'多筆 {len(multi)} 次，其中階梯 {sum(span(v, "t_ver_cb") < 10e6 for v in multi)}，'
              f'且 DDS 接收也同時（全距 < 10 ms）{sum(span(v, "t_ver_rcv") < 10e6 for v in multi)}')

    print('\nD. 各 run 最大 e2e（ms，排序）')
    for name, rows in data.items():
        m = defaultdict(int)
        for r in rows:
            m[r['rep']] = max(m[r['rep']], r.get('e2e_verified', 0))
        print(f'{name}: ' + ' '.join(f'{v / 1e6:.1f}' for v in sorted(m.values())))


if __name__ == '__main__':
    main()
