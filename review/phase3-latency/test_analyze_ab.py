"""裁決規則的合成測試，用基準的實測檔加上已知變化。執行：python3 -m pytest test_analyze_ab.py（需要 numpy）"""
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
RAW = HERE / 'data/cloud-x86/raw'


def run(tmp_path, change):
    for r in range(5):
        d = dict(np.load(RAW / f'ovh_off.{r}.npz'))
        np.savez(tmp_path / f'A_off.{r}.0.npz', **d)
        d = {k: v.copy() for k, v in d.items()}
        change(d, r)
        np.savez(tmp_path / f'B_off.{r}.0.npz', **d)
    out = subprocess.run([sys.executable, str(HERE / 'analyze_ab.py'), str(tmp_path)], check=True, capture_output=True, text=True).stdout
    return out[out.index('== 穩定期 B − A'):]


def test_constant_shift_is_detected_and_disagreement_is_flagged(tmp_path):
    def shift(d, r):
        d['runner_verified'] += 500_000
    out = run(tmp_path, shift)
    for label in ('p50', 'p95', 'p99'):
        row = next(l for l in out.splitlines() if f' {label} ' in l)
        assert 'PROVEN 變大  ← 兩規則不同，舊規則為 NOT PROVEN' in row


def test_noisy_zero_mean_change_is_not_proven(tmp_path):
    def jitter(d, r):
        d['runner_verified'] += [300_000, -300_000, 200_000, -200_000, 0][r]
    out = run(tmp_path, jitter)
    assert all('NOT PROVEN' in l for l in out.splitlines() if l[1:].startswith('off  端到端'))


def test_losing_the_slowest_messages_gives_no_verdict(tmp_path):
    def drop(d, r):
        delay = d['runner_verified'] - d['runner_sent0']
        d['runner_verified'][delay > np.percentile(delay, 70)] = 0
    out = run(tmp_path, drop)
    assert '不給延遲裁決' in out and '遺失 15150' in out and 'PROVEN 變' not in out


def test_non_ok_and_not_ready_give_no_verdict(tmp_path):
    def reject(d, r):
        d['runner_events'][500, 2] = 1
    assert '非OK 5' in run(tmp_path, reject)

    def unready(d, r):
        d['meta_ready'] = np.array(False)
    out = run(tmp_path, unready)
    assert '未就緒段數 5' in out and 'PROVEN 變' not in out


def test_cold_start_counts_loss_as_slow(tmp_path):
    rng = np.random.default_rng(1)
    for version, lost in (('A', 6), ('B', 0)):
        for r in range(5):
            sent = np.tile(np.arange(100) * 10_000_000 + 1, (100, 1))
            got = sent + 2_000_000
            got[:, :lost] = 0
            got[rng.integers(100), 50] = 0
            np.savez(tmp_path / f'{version}_cold.{r}.npz', runner_sent0=sent, runner_verified=got, runner_duplicates=np.zeros_like(sent),
                     non_ok=np.zeros(100, int), meta_sigkill=0)
    out = subprocess.run([sys.executable, str(HERE / 'analyze_ab.py'), str(tmp_path)], check=True, capture_output=True, text=True).stdout
    rows = [l for l in out.splitlines() if l[1:].startswith('cold ')]
    assert [l[0] for l in rows] == ['*', ' ', ' ', ' ']
    assert '-600.0000' in rows[0] and 'PROVEN 變小' in rows[0]
    assert '-60.0000' in rows[3] and 'PROVEN 變小' in rows[3]
