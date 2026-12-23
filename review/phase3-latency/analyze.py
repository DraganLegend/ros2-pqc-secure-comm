#!/usr/bin/env python3
"""由 run_matrix.py 的結果檔產生所有表格。用法：analyze.py <結果目錄> > stats.txt

單位除非註明都是 ms。百分位數用 numpy 預設的線性內插。遺失的訊息沒有延遲值，另外計數，不補值。
"""
import sys
import warnings
from collections import defaultdict
from pathlib import Path

import numpy as np

WARM = 100
Q = [50, 95, 99, 99.9]
T4 = 2.776  # t 分布 97.5% 分位，自由度 4
GROUPS = ['編碼', '簽章', '發布', 'DDS 傳輸', '驗證']


def load(root):
    runs = defaultdict(dict)
    for path in sorted(Path(root).glob('*.npz')):
        name, block = path.name[:-4].rsplit('.', 1)
        if '.partial' not in path.name:
            runs[name][int(block)] = dict(np.load(path))
    return runs


def index_of(d, prefix, tag):
    """訊息在 runner 陣列中的位置：冷啟動另加上第幾次啟動。"""
    index = d[f'{prefix}_{tag}'].astype(np.int64)
    key = f'{prefix}_{tag}@start'
    return index + d[key].astype(np.int64) * WARM if key in d else index


def aligned(d, prefix, field, tag):
    """依 linear.x 對回 runner 的編號；沒有紀錄的為 nan。重複時保留第一筆。"""
    out = np.full(len(d['runner_sent0']), np.nan)
    index, value = index_of(d, prefix, tag), d[f'{prefix}_{field}'].astype(float)
    if len(value) != len(index):
        raise ValueError(f'{prefix}_{field} 長度不符')
    out[index[::-1]] = np.where(value == 0, np.nan, value)[::-1]
    return out


def received(d, prefix):
    """DDS 收到的時間換成單調時鐘。"""
    offset = d[f'{prefix}_offset'].reshape(-1, 2).mean(axis=1)
    key = f'{prefix}_take_tag@start'
    offset = offset[d[key]] if key in d else offset[0]
    d[f'{prefix}_take_received'] = d[f'{prefix}_take_received_rt'] - offset.astype(np.int64)
    return aligned(d, prefix, 'take_received', 'take_tag')


def e2e(d):
    sent, got = d['runner_sent0'].astype(float), d['runner_verified'].astype(float)
    return np.where(got > 0, got - sent, np.nan) / 1e6


def chain(d):
    """端到端路徑上相鄰的時間點；相鄰相減即為各段，總和恰等於端到端。"""
    s, v = (lambda f: aligned(d, 'signer', f, 'tag')), (lambda f: aligned(d, 'verifier', f, 'tag'))
    points = [('', d['runner_sent0'].astype(float)), ('送出端 publish()', d['runner_sent1'].astype(float))]
    for hop, prefix, callback in (('raw', 'signer', s('callback_begin')), ('signed', 'verifier', v('callback_begin')),
                                  ('verified', 'runner', np.where(d['runner_verified'] > 0, d['runner_verified'], np.nan))):
        take = lambda f: aligned(d, prefix, f, 'take_tag')
        points += [(f'{hop}：publish 返回→DDS 收到', received(d, prefix)),
                   (f'{hop}：DDS 收到→開始 take（executor 等待）', take('take_begin')),
                   (f'{hop}：take 與解碼', take('take_end')), (f'{hop}：take→callback', callback)]
        if hop == 'raw':
            points += [('signer：取時間等前置', s('encode_begin')), ('signer：編碼（canonical＋SHA-256）', s('sign_begin')),
                       ('signer：簽章', s('sign_end')), ('signer：組 SignedTwist', s('publish_begin')),
                       ('signer：publish()', s('publish_end'))]
        if hop == 'signed':
            points += [('verifier：檢查與讀公鑰檔', v('key_end')), ('verifier：編碼（canonical＋SHA-256）', v('verify_begin')),
                       ('verifier：ML-DSA 驗章', v('verify_end')), ('verifier：TTL 與重放檢查', v('publish_begin')),
                       ('verifier：publish()', v('publish_end'))]
    names = [name for name, _ in points[1:]]
    return names, np.diff(np.array([value for _, value in points]), axis=0) / 1e6


def group(names, segments):
    pick = lambda *keys: segments[[i for i, n in enumerate(names) if any(n.startswith(k) for k in keys)]].sum(axis=0)
    out = {'編碼': pick('signer：編碼'), '簽章': pick('signer：簽章'), '發布': pick('signer：publish'), 'DDS 傳輸': pick('signed：'),
           '驗證': pick('verifier：檢查', 'verifier：編碼', 'verifier：ML', 'verifier：TTL')}
    out['五段以外'] = segments.sum(axis=0) - sum(out.values())
    return out


def fmt(values, width=8):
    return ' '.join(f'{v:{width}.3f}' for v in values)


def stats(x):
    x = x[~np.isnan(x)]
    return [*np.percentile(x, Q), x.max()] if len(x) else [np.nan] * 5


def table(rows, header):
    print(header)
    for row in rows:
        print(row)
    print()


def phase(d, which):
    """切分規則（PLAN.md）：每個行程啟動後的前 100 筆是暖機，其餘是穩定期。"""
    n = len(d['runner_sent0'])
    warm = np.ones(n, bool) if 'runner_sent0@start' in d else np.arange(n) < WARM
    return warm if which == 'warm' else ~warm


def integrity(runs):
    print('== 1. 完整性：每次執行各段筆數 ==')
    print('條件.回合            送出  簽出  驗證  verified  event  非OK  重複  遺失  SIGKILL  steal%  負載')
    for name, blocks in runs.items():
        for b, d in blocks.items():
            if 'runner_sent0' not in d:
                continue
            count = lambda k: str(len(d[k])) if k in d else '-'
            got = d['runner_verified'] > 0
            seconds = (d['runner_sent0'].max() - d['runner_sent0'].min()) / 1e9
            steal = np.sum(d['runner_steal_ticks']) / 100 / 4 / seconds * 100 if 'runner_sent0@start' not in d else np.nan
            print(f'{name + "." + str(b):20s} {len(got):5d} {count("signer_tag"):>5s} {count("verifier_tag"):>5s} {got.sum():8d} '
                  f'{len(d["runner_events"]):6d} {(d["runner_events"][:, 2] != 0).sum():5d} {d["runner_duplicates"].sum():5d} '
                  f'{(~got).sum():5d} {int(np.max(d["meta_sigkill"])):7d} {steal:7.2f} {float(np.max(d["meta_load"])):6.2f}')
    print()


def percentiles(runs):
    for which, title in (('stable', '穩定期'), ('warm', '暖機（每次啟動的前 100 筆）')):
        print(f'== 2. 端到端延遲，{title} ==')
        print('條件.回合             筆數  遺失      p50      p95      p99    p99.9      max')
        for name, blocks in runs.items():
            pooled = []
            for b, d in blocks.items():
                if 'runner_sent0' not in d or not phase(d, which).any():
                    continue
                x = e2e(d)[phase(d, which)]
                pooled.append(x)
                print(f'{name + "." + str(b):20s} {len(x):5d} {np.isnan(x).sum():5d} {fmt(stats(x))}')
            if pooled:
                x = np.concatenate(pooled)
                print(f'{name + " 合計":18s} {len(x):5d} {np.isnan(x).sum():5d} {fmt(stats(x))}')
        print()


def segments(runs):
    for name, which in (('base', 'stable'), ('base20', 'stable'), ('udp', 'stable'), ('burn8', 'stable'), ('cold_matched', 'warm')):
        blocks = runs.get(name)
        if not blocks:
            continue
        parts = []
        for d in blocks.values():
            names, seg = chain(d)
            parts.append(seg[:, phase(d, which)])
        seg = np.concatenate(parts, axis=1)
        full = ~np.isnan(seg).any(axis=0)
        seg = seg[:, full]
        total = seg.sum(axis=0)
        print(f'== 3. 分段：{name}（{which}，{full.sum()} 筆完整，{(~full).sum()} 筆不完整）==')
        print('    平均      p50      p95      p99    p99.9      max  負值筆數  段落')
        for label, row in zip(names, seg):
            print(f'{row.mean():8.3f} {fmt(stats(row))} {(row < 0).sum():8d}  {label}')
        grouped = group(names, seg)
        print('  -- 對應到五段')
        for label, row in grouped.items():
            print(f'{row.mean():8.3f} {fmt(stats(row))} {(row < 0).sum():8d}  {label}')
        print(f'{total.mean():8.3f} {fmt(stats(total))}           端到端')
        five = sum(grouped[g] for g in GROUPS)
        print(f'五段總和平均 {five.mean():.3f}，端到端平均 {total.mean():.3f}，差額 {total.mean() - five.mean():.3f} ms；'
              f'五段 p50 相加 {sum(np.median(grouped[g]) for g in GROUPS):.3f}（百分位數不可相加，只供參考）\n')


def paired(runs, a, b, which='stable'):
    """同一回合內 b 對 a 的差，回傳 {統計量: 每回合 (a, b)}。"""
    out = defaultdict(list)
    for block in sorted(set(runs.get(a, {})) & set(runs.get(b, {}))):
        xa, xb = (stats(e2e(runs[n][block])[phase(runs[n][block], which)]) for n in (a, b))
        for label, va, vb in zip(['p50', 'p95', 'p99', 'p99.9', 'max'], xa, xb):
            out[label].append((va, vb))
    return {k: np.array(v) for k, v in out.items()}


def interval(x):
    x = np.asarray(x, float)
    half = T4 * x.std(ddof=1) / np.sqrt(len(x)) if len(x) == 5 else np.nan
    return f'{x.mean():+8.4f} [{x.mean() - half:+8.4f}, {x.mean() + half:+8.4f}]'


def overhead(runs):
    print('== 4. 計時的額外負擔：同回合配對差，5 回合平均與 95% t 區間（ms）==')
    for a, b in (('ovh_original', 'ovh_off'), ('ovh_original', 'ovh_on'), ('ovh_off', 'ovh_on')):
        for label, pair in paired(runs, a, b).items():
            diff = pair[:, 1] - pair[:, 0]
            print(f'{b} - {a:13s} {label:6s} {interval(diff)}  每回合 {fmt(diff)}')
        both = [[np.median(runs[n][k]['runner_events'][WARM:, 3]) / 1e6 for n in (a, b)] for k in runs.get(a, {}) if k in runs.get(b, {})]
        diff = [vb - va for va, vb in both]
        print(f'{b} - {a:13s} verify_ns 中位數 {interval(diff)}\n')


def contrasts(runs):
    print('== 5. 單一因素對照（穩定期）：同回合 條件／base 的比值 ==')
    print('條件          統計量   五回合比值                                   幾何平均  比 base 高的回合')
    for name in runs:
        if name in ('base',) or name.startswith(('ovh', 'cold', 'floor')):
            continue
        for label, pair in paired(runs, 'base', name).items():
            ratio = pair[:, 1] / pair[:, 0]
            print(f'{name:12s} {label:6s} {fmt(ratio)}  {np.exp(np.log(ratio).mean()):8.3f}  {(ratio > 1).sum()}/{len(ratio)}')
    pairs = paired(runs, 'burn8', 'burn8_nice')
    for label, pair in pairs.items():
        ratio = pair[:, 1] / pair[:, 0]
        print(f'burn8_nice／burn8 {label:6s} {fmt(ratio)}  {np.exp(np.log(ratio).mean()):8.3f}  {(ratio > 1).sum()}/{len(ratio)}')
    print()


def gc_overlap(d, sent, got):
    """每筆訊息期間內 signer 與 verifier 的 GC 時間合計（ms）。"""
    total = np.zeros(len(sent))
    longest = {}
    for prefix in ('signer', 'verifier'):
        begin, end, gen = (d[f'{prefix}_gc_{k}'] for k in ('begin', 'end', 'generation'))
        n = min(len(begin), len(end))
        for g in range(3):
            span = (end[:n] - begin[:n])[gen[:n] == g] / 1e6
            if len(span):
                longest[f'{prefix} gen{g}'] = (len(span), float(np.median(span)), float(span.max()))
        for lo, hi in zip(begin[:n], end[:n]):
            i = np.searchsorted(sent, hi) - 1
            for j in (i, i - 1, i - 2):
                if 0 <= j and got[j] > lo and sent[j] < hi:
                    total[j] += (min(hi, got[j]) - max(lo, sent[j])) / 1e6
    return total, longest


def gc_counts(runs):
    print('== 5b. GC：第一筆送出前與之後的回收次數（signer / verifier，每回合）==')
    for name, blocks in runs.items():
        rows = []
        for d in blocks.values():
            if 'signer_gc_begin' in d and 'runner_sent0@start' not in d:
                before = [d[f'{p}_gc_begin'] < d['runner_sent0'][0] for p in ('signer', 'verifier')]
                rows.append('/'.join(str(int(x.sum())) for x in before) + '→' + '/'.join(str(int((~x).sum())) for x in before))
        if rows:
            print(f'{name:14s} ' + '  '.join(rows))
    print()


def tail(runs):
    print('== 6. 尾端歸因：各條件最慢 1% 的訊息，超出中位數的時間落在哪一段 ==')
    for name in ('base', 'gc_off', 'nice', 'exec_poll', 'exec_multi', 'nocrypto', 'udp', 'best_effort', 'burn8', 'burn8_nice', 'base20'):
        shares, overlap_tail, overlap_rest, collected, count = [], [], [], None, 0
        for d in runs.get(name, {}).values():
            names, seg = chain(d)
            keep = phase(d, 'stable') & ~np.isnan(seg).any(axis=0)
            total = seg.sum(axis=0)
            slow = keep & (total >= np.percentile(total[keep], 99))
            shares.append((seg[:, slow] - np.median(seg[:, keep], axis=1, keepdims=True)).sum(axis=1))
            overlap, collected = gc_overlap(d, d['runner_sent0'], d['runner_verified'])
            overlap_tail.append(overlap[slow]); overlap_rest.append(overlap[keep & ~slow])
            count += slow.sum()
        if not shares:
            continue
        share = np.sum(shares, axis=0)
        a, b = np.concatenate(overlap_tail), np.concatenate(overlap_rest)
        print(f'-- {name}：{count} 筆；GC 重疊的訊息比例 尾端 {np.mean(a > 0):.1%}、其餘 {np.mean(b > 0):.1%}；'
              f'GC 時間占尾端超額 {(a.sum() - b.mean() * len(a)) / share.sum():.1%}')
        for i in np.argsort(-share)[:7]:
            print(f'   {share[i] / share.sum():6.1%}  {names[i]}')
        kinds = {k: sum(share[i] for i, n in enumerate(names) if test(n)) / share.sum() for k, test in (
            ('三段 executor 等待', lambda n: 'executor' in n), ('三段 publish 返回→DDS 收到', lambda n: 'DDS 收到（' not in n and '→DDS 收到' in n),
            ('簽章與驗章', lambda n: '：簽章' in n or 'ML-DSA' in n))}
        print('   小計 ' + '、'.join(f'{k} {v:.1%}' for k, v in kinds.items()))
        if name == 'base':
            for k, (n, median, longest) in collected.items():
                print(f'   最後一回合 {k}：{n} 次，中位 {median:.3f}，最長 {longest:.3f} ms')
    print()


def scheduling(runs):
    print('== 7. 節點在穩定期每秒等待 CPU 的時間與切換次數（signer / verifier，5 回合平均）==')
    for name, blocks in runs.items():
        rows = [(d['runner_sched'][1] - d['runner_sched'][0]) / ((d['runner_sent0'][-1] - d['runner_sent0'][WARM]) / 1e9)
                for d in blocks.values() if 'runner_sched' in d and 'runner_sent0@start' not in d]
        if rows:
            m = np.mean(rows, axis=0)
            print(f'{name:14s} ' + ' | '.join(f'CPU {r[0] / 1e6:6.1f} ms/s 等待 {r[1] / 1e6:6.2f} ms/s 非自願切換 {r[3]:6.1f}/s' for r in m))
    print()


def cold(runs):
    print('== 8. 冷啟動：每次啟動 100 筆 ==')
    print('條件           啟動數  有遺失  有>10ms  有>50ms |  第0筆 p50/max    第1-9筆 p50/max   第10-99筆 p50/max')
    for name, blocks in runs.items():
        if not name.startswith('cold') or not blocks:
            continue
        for label, group_ in [*((f'{name}.{b}', [d]) for b, d in blocks.items()), (f'{name} 合計', list(blocks.values()))]:
            x = np.concatenate([e2e(d).reshape(-1, WARM) for d in group_])
            big = np.nan_to_num(x)
            part = ' '.join(f'{np.nanmedian(p):7.3f} {np.nanmax(p):8.3f} |' for p in (x[:, :1], x[:, 1:10], x[:, 10:]))
            print(f'{label:16s} {len(x):5d} {np.isnan(x).any(axis=1).sum():6d} {(big > 10).any(axis=1).sum():7d} {(big > 50).any(axis=1).sum():7d} | {part}')
    for name in ('cold_matched', 'cold_precall', 'cold_product'):
        if name not in runs:
            continue
        seg = np.concatenate([chain(d)[1].reshape(23, -1, WARM) for d in runs[name].values()], axis=1)
        names = chain(next(iter(runs[name].values())))[0]
        print(f'\n-- {name}：第 0 筆與第 10-99 筆的各段中位數，以及第 0 筆的最大值')
        for i, label in enumerate(names):
            print(f'{np.nanmedian(seg[i, :, 0]):8.3f} {np.nanmedian(seg[i, :, 10:]):8.3f} {np.nanmax(seg[i, :, 0]):8.3f}  {label}')
    print('\n-- 有 >10 ms 的啟動：最大值分布（ms）')
    for name, blocks in runs.items():
        if name.startswith('cold'):
            top = np.concatenate([np.nan_to_num(e2e(d).reshape(-1, WARM)).max(axis=1) for d in blocks.values()])
            top = top[top > 10]
            print(f'{name:14s} n={len(top)} ' + (fmt(np.percentile(top, [0, 25, 50, 75, 100])) if len(top) else ''))
    print()


def floor(runs):
    print('== 9. 機器本底（不含 ROS），µs ==')
    for b, d in runs.get('floor', {}).items():
        late, gap = d['sleep_late'] / 1e3, d['spin_gap'] / 1e3
        print(f'回合 {b}：計時器喚醒延遲 p50/p99/p99.9/max {fmt(np.percentile(late, [50, 99, 99.9, 100]))}；'
              f'30 秒忙碌迴圈 >20 µs 的空隙 {len(gap)} 個，最長 {gap.max() if len(gap) else 0:.1f}，合計 {gap.sum() / 30e6:.3%} 的時間')
    print()


def main():
    warnings.filterwarnings('ignore', category=RuntimeWarning)  # 空組顯示為 nan
    runs = load(sys.argv[1])
    for step in (integrity, percentiles, segments, overhead, contrasts, gc_counts, tail, scheduling, cold, floor):
        try:
            step(runs)
        except (KeyError, ValueError) as exc:
            print(f'[{step.__name__} 無法計算：{exc!r}]\n')


if __name__ == '__main__':
    main()
