#!/usr/bin/env python3
"""列出每次執行前 6 筆的時間軸（ms，以 runner 首次 publish 為 0），只列 hop 延遲 > 10 ms 的執行。
用法：first_msgs.py <目錄> <條件>
每筆：idx  raw: publish→DDS接收→callback  | signed: publish→DDS接收→callback  | matched 數（publish 當下 raw/signed）
"""
import sys
from pathlib import Path
from analyze import load_run
import json

src, cond = Path(sys.argv[1]), sys.argv[2]
for f in sorted(src.glob(f'{cond}.*.runner.json')):
    base = str(f)[:-len('.runner.json')]
    rows = load_run(base)
    d = {r: json.load(open(f'{base}.{r}.json')) for r in ('signer', 'verifier', 'runner')}
    t0 = rows[0]['t_send']
    ms = lambda t: f'{(t - t0) / 1e6:6.1f}'
    if not any(r.get('raw_dds', 0) + r.get('sig_wait', 0) > 10e6 or r.get('age', 0) > 10e6 or r['lost_at'] for r in rows):
        continue
    print(f'{f.name}: node 就緒 ' + ' '.join(f'{r}={ms(d[r]["t_node"])}' for r in d))
    for r in rows[:6]:
        if 'raw_dds' not in r:
            print(f'  {r["idx"]} 送出 {ms(r["t_send"])} 遺失/不完整 lost_at={r["lost_at"]} matched={r["raw_matched"]}/{r.get("signed_matched", "-")} age={r.get("age", 0) / 1e6:.1f}')
            continue
        srcv = r['t_send'] + r['raw_dds']
        print(f'  {r["idx"]} raw {ms(r["t_send"])}→{ms(srcv)}→{ms(srcv + r["sig_wait"])} | signed {ms(r["t_signed"])}→{ms(r["t_ver_rcv"])}→{ms(r["t_ver_cb"])} | matched {r["raw_matched"]}/{r["signed_matched"]} | age {r["age"] / 1e6:.1f}')
