#!/usr/bin/env python3
"""版本比較與修正前基準的表格。

  analyze_ab.py <ab_matrix.py 的結果目錄>                 A/B 比較
  analyze_ab.py <run_matrix.py 的結果目錄> --baseline     只列修正前基準（ovh_off、ovh_on）

裁決規則（寫於任何 A/B 執行之前）：每輪算一個 B−A。平均差的絕對值必須大於 A、B 各自輪次間標準差中較大的一個，
而且平均差的 95% t 區間不含 0，才標 PROVEN；其餘標 NOT PROVEN。NOT PROVEN 不代表兩版相同。
未就緒、遺失、紀錄筆數不足都照實列出，不會自動剔除或補值。
"""
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

WARM = 100
LABELS = ['p50', 'p95', 'p99', 'p99.9', 'max']
T = {2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262, 11: 2.228, 12: 2.201}
# 五段的定義與 PLAN.md 相同，只用產品自己的紀錄。
STAGES = {'編碼': (('signer', 'encode_begin'), ('signer', 'sign_begin')), '簽章': (('signer', 'sign_begin'), ('signer', 'sign_end')),
          '發布': (('signer', 'publish_begin'), ('signer', 'publish_end')),
          'DDS 傳輸': (('signer', 'publish_end'), ('verifier', 'callback_begin')),
          '驗證': (('verifier', 'callback_begin'), ('verifier', 'publish_begin'))}


def summary(x):
    x = x[~np.isnan(x)]
    return np.array([*np.percentile(x, [50, 95, 99, 99.9]), x.max()] if len(x) else [np.nan] * 5)


def fmt(values):
    return ' '.join(f'{v:8.3f}' for v in values)


def by_message(d, role, field):
    """依 linear.x 對應，不使用 sequence，所以不受 sequence 起始值影響。"""
    out = np.full(len(d['runner_sent0']), np.nan)
    index, value = d[f'{role}_tag'].astype(int), d[f'{role}_{field}'].astype(float)
    out[index[::-1]] = np.where(value == 0, np.nan, value)[::-1]
    return out


def read(path):
    d = dict(np.load(path))
    sent, got = d['runner_sent0'].astype(float), d['runner_verified'].astype(float)
    row = {'e2e': np.where(got > 0, got - sent, np.nan)[WARM:] / 1e6, 'sent': len(sent), 'ready': bool(d.get('meta_ready', True)),
           'bad': int((d['runner_events'][:, 2] != 0).sum()), 'dup': int(d['runner_duplicates'].sum()), 'load': float(d['meta_load']),
           'cpu': (d['runner_sched'][1] - d['runner_sched'][0])[:, 0].sum() / 1e3 / (len(sent) - WARM), 'sigkill': int(d['meta_sigkill'])}
    if 'signer_tag' in d or 'verifier_tag' in d:
        row['records'] = (len(d.get('signer_tag', [])), len(d.get('verifier_tag', [])))
        if row['records'][0]:
            row['stages'] = {k: ((by_message(d, *b) - by_message(d, *a)) / 1e6)[WARM:] for k, (a, b) in STAGES.items()}
    return row


def load(root, baseline):
    runs = defaultdict(lambda: defaultdict(list))
    for path in sorted(Path(root).glob('*.npz')):
        parts = path.name.split('.')
        if 'partial' in parts or (baseline and parts[0] not in ('ovh_off', 'ovh_on')):
            continue
        runs[parts[0]][int(parts[1])].append(read(path))
    return runs


def spread(rows):
    rows = np.array(rows)
    return rows.std(axis=0, ddof=1) if len(rows) > 1 else np.full(rows.shape[1], np.nan)


def table(runs):
    print('== 端到端，穩定期（ms）；完整性欄位含暖機 ==')
    print('版本.輪              筆數  遺失      p50      p95      p99    p99.9      max | 非OK 重複 未就緒 SIGKILL 節點CPU µs/筆 負載  計時紀錄 signer/verifier/送出')
    result = {}
    for name, rounds in runs.items():
        rows, pooled = [], []
        for r, parts in sorted(rounds.items()):
            x = np.concatenate([p['e2e'] for p in parts])
            rows.append(summary(x)); pooled.append(x)
            total = lambda k: sum(p[k] for p in parts)
            records = ''
            if 'records' in parts[0]:
                s, v = (sum(p['records'][i] for p in parts) for i in (0, 1))
                records = f'{s}/{v}/{total("sent")}' + ('' if s == total('sent') else '  ← signer 紀錄不足，分段不可採用')
            print(f'{name + "." + str(r):18s} {len(x):6d} {np.isnan(x).sum():5d} {fmt(rows[-1])} | {total("bad"):4d} {total("dup"):4d} '
                  f'{sum(not p["ready"] for p in parts):5d} {total("sigkill"):7d} {np.mean([p["cpu"] for p in parts]):13.0f} {parts[0]["load"]:5.2f}  {records}')
        x = np.concatenate(pooled)
        print(f'{name + " 合計":16s} {len(x):6d} {np.isnan(x).sum():5d} {fmt(summary(x))}')
        print(f'{name + " 輪次間標準差":27s}    {fmt(spread(rows))}')
        print(f'{name + " 輪次間最小":27s}     {fmt(np.min(rows, axis=0))}\n{name + " 輪次間最大":27s}     {fmt(np.max(rows, axis=0))}\n')
        result[name] = rows
    return result


def usable(parts):
    return all('stages' in p and p['records'][0] == p['sent'] for p in parts)


def stages(runs):
    print('== 五段，穩定期（ms），只有計時開啟時才有 ==')
    result = defaultdict(dict)
    for name, rounds in runs.items():
        good = {r: parts for r, parts in sorted(rounds.items()) if usable(parts)}
        if not good:
            if any('records' in p for parts in rounds.values() for p in parts):
                print(f'{name}：signer 紀錄不足，不列分段')
            continue
        print(f'{name}（{len(good)}/{len(rounds)} 輪可用）        p50      p95      p99    p99.9      max   無法計算筆數')
        for stage in STAGES:
            per_round = [np.concatenate([p['stages'][stage] for p in parts]) for parts in good.values()]
            x = np.concatenate(per_round)
            print(f'  {stage:10s} {fmt(summary(x))} {np.isnan(x).sum():6d}   每輪 p50：{fmt([np.nanmedian(v) for v in per_round])}')
            result[name][stage] = {r: summary(v) for r, v in zip(good, per_round)}
    print()
    return result


def verdict(a, b):
    a, b = np.array(a), np.array(b)
    diff, n = b - a, len(a)
    if n < 2:
        return diff.mean(), np.nan, np.nan, 'NOT PROVEN（只有一輪）'
    half = T.get(n, 2.0) * diff.std(ddof=1) / np.sqrt(n)
    noise = max(a.std(ddof=1), b.std(ddof=1))
    proven = n >= 5 and abs(diff.mean()) > noise and abs(diff.mean()) > half
    return diff.mean(), half, noise, 'PROVEN' if proven else 'NOT PROVEN' + ('（不足 5 輪）' if n < 5 else '')


def compare(runs, rows, stage_rows):
    print('== B − A（ms；負值表示修正後較快）==')
    print('設定 項目          統計量    平均差      95% 區間                輪次間標準差  裁決')

    def line(setting, item, label, a, b):
        mean, half, noise, text = verdict(a, b)
        print(f'{setting:4s} {item:12s} {label:6s} {mean:+9.4f}  [{mean - half:+9.4f}, {mean + half:+9.4f}]  {noise:9.4f}  {text}')

    for setting in ('off', 'on'):
        a, b = f'A_{setting}', f'B_{setting}'
        if a not in rows or b not in rows:
            continue
        if sorted(runs[a]) != sorted(runs[b]) or len({len(p) for n in (a, b) for p in runs[n].values()}) != 1:
            print(f'{setting}：A、B 的輪數或段數不同，量測尚未跑完，不比較')
            continue
        for i, label in enumerate(LABELS):
            line(setting, '端到端', label, [r[i] for r in rows[a]], [r[i] for r in rows[b]])
        common = [s for s in STAGES if s in stage_rows.get(a, {}) and s in stage_rows.get(b, {})]
        for stage in common:
            both = sorted(set(stage_rows[a][stage]) & set(stage_rows[b][stage]))
            for i in (0, 2):
                line(setting, stage, LABELS[i], [stage_rows[a][stage][r][i] for r in both], [stage_rows[b][stage][r][i] for r in both])


if __name__ == '__main__':
    baseline = '--baseline' in sys.argv
    data = load(sys.argv[1], baseline)
    if not data:
        raise SystemExit('沒有結果檔')
    totals = table(data)
    per_stage = stages(data)
    if not baseline:
        compare(data, totals, per_stage)
