"""從原始檔檢查：啟動期機制、executor 等待的歸類、漂移尺度、配對比較的解析度。用法：checks.py <raw 目錄>"""
import sys, numpy as np
R = sys.argv[1]
L = lambda n, b: np.load(f'{R}/{n}.{b}.npz')
pc = lambda v, *p: '/'.join(f'{x:.2f}' for x in np.percentile(v, p))
print('1. 冷啟動：每次啟動的 >10 ms、遺失；遺失是否全在最前面；最大延遲')
for n in ('cold_product', 'cold_ack10', 'cold_ack200', 'cold_matched', 'cold_precall'):
    S = []; allmax = []; prefix = 0; losing = 0; early = [0, 0]
    for b in range(5):
        d = L(n, b); g = d['runner_verified'].reshape(100, 100).astype(float); s = d['runner_sent0'].reshape(100, 100)
        x = np.where(g > 0, (g - s) / 1e6, np.nan); t = np.nanmax(x, 1) > 10; m = np.isnan(x)
        S.append((int(t.sum()), int(m.sum()), int((m.any(1)).sum()))); allmax.append(np.nanmax(x))
        for r in m:
            if r.any(): losing += 1; prefix += r[:r.sum()].all()
        early[0] += int(t[:50].sum()); early[1] += int(t[50:].sum())
    print(n, '每回合(長尾啟動,遺失筆數,有遺失的啟動)', S, '遺失為開頭連續', f'{prefix}/{losing}', 'max', np.round(allmax, 1), '回合前半/後半長尾啟動', early)
print('\n2. cold_product：signer / verifier 端「DDS 收到 → take」>10 ms 的訊息，是否與同一次啟動較早編號的訊息同時放行（可靠傳輸依序交付），而非等 executor')
for role in ('signer', 'verifier'):
    held = released = 0; idle = []
    for b in range(5):
        d = L('cold_product', b); st = d[f'{role}_take_tag@start']; rc, bg, tg = d[f'{role}_take_received_rt'].astype(float), d[f'{role}_take_begin'], d[f'{role}_take_tag']
        off = d[f'{role}_offset'].reshape(100, 2).mean(1)
        for k in range(100):
            i = np.where(st == k)[0]; r = rc[i] - off[k]; w = (bg[i] - r) / 1e6
            for j in np.where(w > 10)[0]:
                held += 1
                # 較早取出的訊息中，是否有比自己更晚才由 DDS 收到的（表示被前一筆擋住）
                released += bool(j and r[:j].max() > r[j])
    print(role, '等待 >10 ms 筆數', held, '其中前面有更晚才收到的訊息', released)
print('\n3. 漂移尺度：穩定期每 1,000 筆的 p50，單次執行內全距；相鄰執行之間')
for n in ('base', 'ovh_original', 'ovh_off', 'ovh_on'):
    for b in range(5):
        d = L(n, b); x = (d['runner_verified'].astype(float) - d['runner_sent0'])[100:] / 1e6
        p = np.median(x.reshape(10, 1000), 1); print(f'{n}.{b}', np.round(p, 2), '全距 %.2f' % np.ptp(p))
print('\n4. 每次啟動（cold_matched，第 20-99 筆的 p50）：啟動間 SD 與相鄰相關')
for b in range(5):
    d = L('cold_matched', b); x = ((d['runner_verified'].astype(float) - d['runner_sent0']) / 1e6).reshape(100, 100)[:, 20:]; p = np.nanmedian(x, 1)
    print(b, 'SD %.3f' % p.std(ddof=1), 'lag1 r=%.2f' % np.corrcoef(p[:-1], p[1:])[0, 1], 'min/max %.2f/%.2f' % (p.min(), p.max()), '相鄰差 SD %.3f' % np.diff(p).std(ddof=1))
