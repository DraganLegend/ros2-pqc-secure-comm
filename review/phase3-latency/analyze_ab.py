#!/usr/bin/env python3
"""版本比較與修正前基準的表格。

  analyze_ab.py <ab_matrix.py 的結果目錄>                 A/B 比較
  analyze_ab.py <run_matrix.py 的結果目錄> --baseline     只列修正前基準（ovh_off、ovh_on）

裁決規則（在看到任何修正版數據之前寫定；經反駁討論串指出缺口後修訂過一次）：每輪算一個 B−A。
- 主要指標三項，在看到任何修正版數據前指定：計時關閉的端到端 p50、p99，與冷啟動的遺失筆數。輸出以 * 標記。
  其餘都是次要，只當線索：每列約有 5% 機會誤判（估算），全部約 24 列，沒有差異時也可能出現一個 PROVEN。
- 主要規則：平均差的絕對值大於「各輪差值的標準差」，而且平均差的 95% t 區間不含 0，才是 PROVEN。至少 5 輪。
- 舊規則並列：改與 A、B 各自輪次間標準差中較大者相比。它把主機漂移也算進變異，所以較嚴。兩者不同時標「兩規則不同」。
- 門檻：平均差要超過多少才會是 PROVEN（主要／舊）。80%：依主要規則的 t 檢定，真實差異約要多大才有八成機會被判出。
- NOT PROVEN 只代表沒有證明有差異，不代表沒有變慢；小於門檻的變慢這次量測看不出來。
- 穩定期：任一版有遺失、非 OK、重複或未就緒（含暖機），該設定不給延遲裁決，只列筆數。遺失的訊息沒有延遲值，
  剩下的百分位數會偏低。
- 啟動期：遺失就是結果之一，所以把遺失視為「無限慢」，只對不受倖存偏差影響的統計量裁決。
"""
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

WARM = 100
LABELS = ['p50', 'p95', 'p99', 'p99.9', 'max']
T80 = {5: 0.941, 6: 0.920, 7: 0.906, 8: 0.896, 9: 0.889, 10: 0.883, 11: 0.879, 12: 0.876}  # 單尾 80% 分位，自由度 n−1
SLOW = 10.0  # ms，啟動期「慢」的界線，沿用 PLAN.md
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
    row = {'lost': int((got == 0).sum()), 'e2e': np.where(got > 0, got - sent, np.nan)[WARM:] / 1e6, 'sent': len(sent), 'ready': bool(d.get('meta_ready', True)),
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
        if 'partial' in parts or '_cold' in parts[0] or (baseline and parts[0] not in ('ovh_off', 'ovh_on')):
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
    """回傳一行要用的數字與裁決。"""
    a, b = np.array(a, float), np.array(b, float)
    diff, n = b - a, len(a)
    out = {'mean': diff.mean(), 'half': np.nan, 'sd': np.nan, 'gate': np.nan, 'old_gate': np.nan, 'power80': np.nan, 'text': 'NOT PROVEN'}
    if not np.isfinite(diff).all():
        return {**out, 'text': '無法裁決（有一輪沒有數值）'}
    if n < 2:
        return {**out, 'text': 'NOT PROVEN（不足 5 輪）'}
    sd, t = diff.std(ddof=1), T.get(n, 2.0)
    half = t * sd / np.sqrt(n)
    gate, old = max(sd, half), max(a.std(ddof=1), b.std(ddof=1), half)
    out.update(half=half, sd=sd, gate=gate, old_gate=old)
    if n < 5:
        return {**out, 'text': 'NOT PROVEN（不足 5 輪）'}
    out['power80'] = (t + T80.get(n, 0.87)) * sd / np.sqrt(n)
    new_ok, old_ok = abs(out['mean']) > gate, abs(out['mean']) > old
    text = ('PROVEN ' + ('變大' if out['mean'] > 0 else '變小')) if new_ok else 'NOT PROVEN'
    if new_ok != old_ok:
        text += f'  ← 兩規則不同，舊規則為 {"PROVEN" if old_ok else "NOT PROVEN"}'
    return {**out, 'text': text}


HEADER = '（* 為事前指定的主要指標，其餘為次要）\n 設定 項目          統計量    平均差      95% 區間                差值標準差  門檻（主要／舊）       80%      裁決'


PRIMARY = {('off', '端到端', 'p50'), ('off', '端到端', 'p99'), ('cold', '遺失筆數', '每輪')}


def line(setting, item, label, a, b):
    v = verdict(a, b)
    print(f'{"*" if (setting, item, label) in PRIMARY else " "}{setting:4s} {item:12s} {label:6s} {v["mean"]:+9.4f}  [{v["mean"] - v["half"]:+9.4f}, {v["mean"] + v["half"]:+9.4f}]  '
          f'{v["sd"]:9.4f}  {v["gate"]:8.4f}／{v["old_gate"]:8.4f}  {v["power80"]:8.4f}  {v["text"]}')


def problems(runs, name):
    parts = [p for rounds in runs[name].values() for p in rounds]
    return {'遺失': sum(p['lost'] for p in parts), '非OK': sum(p['bad'] for p in parts), '重複': sum(p['dup'] for p in parts),
            '未就緒段數': sum(not p['ready'] for p in parts)}


def compare(runs, rows, stage_rows):
    print('== 穩定期 B − A（ms；負值表示修正後較快）。NOT PROVEN 不代表沒有變慢 ==')
    for setting in ('off', 'on'):
        a, b = f'A_{setting}', f'B_{setting}'
        if a not in rows and b not in rows:
            continue
        if a not in rows or b not in rows or sorted(runs[a]) != sorted(runs[b]) or len({len(p) for n in (a, b) for p in runs[n].values()}) != 1:
            print(f'{setting}：A、B 的輪數或段數不同，量測尚未跑完，不比較')
            continue
        found = {n: problems(runs, n) for n in (a, b)}
        if any(v for p in found.values() for v in p.values()):
            print(f'{setting}：不給延遲裁決。' + '；'.join(f'{n} ' + '、'.join(f'{k} {v}' for k, v in p.items()) for n, p in found.items())
                  + f'（各送出 {sum(p["sent"] for r in runs[a].values() for p in r)} 筆，含暖機）')
            continue
        print(HEADER)
        for i, label in enumerate(LABELS):
            line(setting, '端到端', label, [r[i] for r in rows[a]], [r[i] for r in rows[b]])
        for stage in [s for s in STAGES if s in stage_rows.get(a, {}) and s in stage_rows.get(b, {})]:
            both = sorted(set(stage_rows[a][stage]) & set(stage_rows[b][stage]))
            for i in (0, 2):
                line(setting, stage, LABELS[i], [stage_rows[a][stage][r][i] for r in both], [stage_rows[b][stage][r][i] for r in both])
    print()


def cold(root):
    """啟動期。每個檔是一輪，每列一次啟動。"""
    keys = ['遺失筆數', f'遺失或>{SLOW:.0f}ms 筆數', f'遺失或>{SLOW:.0f}ms 啟動數', '首筆送達 ms']
    data = defaultdict(dict)
    for path in sorted(Path(root).glob('*_cold.*.npz')):
        if '.partial' in path.name:
            continue
        name, r, _ = path.name.split('.')
        d = dict(np.load(path))
        sent, got = d['runner_sent0'].astype(float), d['runner_verified'].astype(float)
        delay = np.where(got > 0, got - sent, np.inf) / 1e6
        first = np.where(got > 0, got, np.inf).min(axis=1) - sent[:, 0]
        values = [np.isinf(delay).sum(), (delay > SLOW).sum(), (delay > SLOW).any(axis=1).sum(), np.median(first) / 1e6]
        data[name][int(r)] = (values, delay, int(d['non_ok'].sum()), int(d['runner_duplicates'].sum()), int(d['meta_sigkill']))
    if not data:
        return
    print('== 啟動期（冷啟動，不等配對，計時關閉）。與穩定期分開解讀 ==')
    print('遺失包含被 verifier 拒絕的訊息；「首筆送達」是從送出第 0 筆到第一次收到任何 verified，每輪取各次啟動的中位數。')
    print('版本.輪     啟動   送出  ' + '  '.join(keys) + ' | 非OK 重複 SIGKILL | 只算有送達的：p50 p95 p99 max（有倖存偏差，不裁決）')
    for name, rounds in sorted(data.items()):
        for r, (values, delay, bad, dup, killed) in sorted(rounds.items()):
            print(f'{name}.{r}  {len(delay):5d} {delay.size:6d}  {values[0]:8d}  {values[1]:14d}  {values[2]:14d}  {values[3]:10.1f} | '
                  f'{bad:4d} {dup:4d} {killed:4d} | {fmt(summary(delay[np.isfinite(delay)])[[0, 1, 2, 4]])}')
    a, b = data.get('A_cold', {}), data.get('B_cold', {})
    if not a or sorted(a) != sorted(b) or len({v[1].shape for d in (a, b) for v in d.values()}) != 1:
        print('A、B 的輪數或啟動次數不同，量測尚未跑完，不比較\n')
        return
    print('\n啟動期 B − A（每輪一個值；負值表示修正後較少或較快）。NOT PROVEN 不代表沒有變差\n' + HEADER)
    for i, key in enumerate(keys):
        line('cold', key, '每輪', [a[r][0][i] for r in sorted(a)], [b[r][0][i] for r in sorted(b)])


if __name__ == '__main__':
    baseline = '--baseline' in sys.argv
    data = load(sys.argv[1], baseline)
    if data:
        totals = table(data)
        per_stage = stages(data)
        if not baseline:
            compare(data, totals, per_stage)
    if not baseline:
        cold(sys.argv[1])
