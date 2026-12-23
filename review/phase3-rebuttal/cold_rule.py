"""用法：cold_rule.py <8085a3a 的 phase3-latency 目錄> <raw 目錄>
離線重抽樣，不是量測：以對方 cold_product 的 5×100 次真實冷啟動，估計新版啟動期四個指標的誤判率與可偵測差異。
每輪 A、B 各從同一批（同一時段）100 次啟動有放回抽 100 次；裁決直接呼叫對方的 verdict()。"""
import sys, numpy as np
sys.path.insert(0, sys.argv[1]); import analyze_ab as ab
V = []
for b in range(5):
    d = np.load(f'{sys.argv[2]}/cold_product.{b}.npz'); s = d['runner_sent0'].astype(float).reshape(100, -1); g = d['runner_verified'].astype(float).reshape(s.shape)
    x = np.where(g > 0, g - s, np.inf) / 1e6; f = np.where(g > 0, g, np.inf).min(1) - s[:, 0]
    V.append(np.c_[np.isinf(x).sum(1), (x > 10).sum(1), (x > 10).any(1), f / 1e6]); print('批', b, x.shape, '遺失', V[-1][:, 0].sum(), '遺失或>10ms', V[-1][:, 1].sum(), '啟動數', V[-1][:, 2].sum(), '首筆中位 ms', round(np.median(V[-1][:, 3]), 1))
R = np.random.default_rng(20261224); N = 4000; K = ['遺失筆數', '遺失或>10ms 筆數', '遺失或>10ms 啟動數', '首筆送達 ms']
def draw():
    o = np.empty((6, 4))
    for r in range(6):
        v = V[r % 5][R.integers(0, 100, 100)]; o[r] = [*v[:, :3].sum(0), np.median(v[:, 3])]
    return o
P = [(draw(), draw()) for _ in range(N)]
for i, k in enumerate(K):
    def rate(e):
        n = o = 0
        for a, b in P[:1000] if e else P:
            v = ab.verdict(a[:, i], b[:, i] + e); m = abs(v['mean']); n += m > v['gate']; o += m > v['old_gate']
        return n / (1000 if e else N), o / (1000 if e else N)
    z = rate(0); need = []
    for j in (0, 1):
        lo, hi = 0., 2000.
        for _ in range(16):
            q = (lo + hi) / 2; lo, hi = (q, hi) if rate(q)[j] < .8 else (lo, q)
        need.append(hi)
    print(f'{k}：誤判 新 {z[0]:.3f} 舊 {z[1]:.3f}；八成檢出所需差異（每輪 100 次啟動） 新 {need[0]:.1f} 舊 {need[1]:.1f}')
