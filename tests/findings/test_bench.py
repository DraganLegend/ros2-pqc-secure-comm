"""benchmark 相關發現。使用未修改的 latency_runner、signer、verifier 與繪圖腳本。每個測試須有自己的 ROS_DOMAIN_ID。"""
import csv
import os
import signal
import subprocess
import sys
import time

import pytest

from lib import REPO, need, tmpdir

RATE = 20.0


def start_nodes(rig):
    s = rig.signer()
    rig.verifier()
    rig.verifier_up()
    rig.signer_matched()
    return s


def start_runner(rig, count):
    out = tmpdir() / 'out.csv'
    return rig.node('ros2_pqc_bench', 'latency_runner', mode='app_sig', count=count, rate_hz=RATE, output_csv=out), out


def runner_first(rig, count=80):
    """runner 先啟動約 1 s，signer 與 verifier 才啟動：確定性地製造「尚未配對就發佈」。"""
    before = rig.n.count_publishers('/cmd_vel/raw')
    r, out = start_runner(rig, count)
    need(rig.until(lambda: rig.n.count_publishers('/cmd_vel/raw') > before, 15), 'runner 未啟動')
    rig.spin(1.0)
    rig.signer()
    rig.verifier()
    rig.verifier_up()
    return r, out


def drain(rig, r, count):
    """等到 runner 結束，或命令流停止 1.5 s。整段都沒有命令被簽出時回傳 False。"""
    def idle():
        return not r.alive() or (rig.signed_t and time.monotonic() - rig.signed_t[-1] > 1.5)
    ok = rig.until(idle, count / RATE + 12)
    rig.spin(0.3)
    return ok and bool(rig.signed)


def rows(path):
    return list(csv.DictReader(open(path)))


def commands(rig):
    """實際通過驗證的命令編號（runner 寫在 linear.x）。負數是量測前的探針，不屬於量測。"""
    return sorted(int(m.linear.x) for m in rig.verified if m.linear.x >= 0)


def signed_commands(rig):
    return {int(m.command.linear.x) for m in rig.signed if m.command.linear.x >= 0}


def lose_some(rig, count=100):
    """量測中途暫停 signer 1 s，讓 raw 佇列（深度 10）溢位而遺失，與啟動時序（P1-17）無關。"""
    s = start_nodes(rig)
    r, out = start_runner(rig, count)
    need(rig.until(lambda: len(signed_commands(rig)) >= 12, 40), '命令流未開始')
    s.send(signal.SIGSTOP)
    rig.spin(1.0)                         # 20 筆命令，超過佇列深度
    s.send(signal.SIGCONT)
    need(drain(rig, r, count), '命令流沒有停止')
    first = min(signed_commands(rig))
    lost = sorted(set(range(first, count)) - set(commands(rig)))
    need(lost, '停頓 1 s 沒有造成中途遺失')
    return r, out, lost


def clean_run(rig, count=40):
    """正常順序啟動。runner 不等配對，仍可能漏掉開頭數筆至數十筆（P1-17 本身），因此最多試 8 次取一次無遺失的執行。"""
    for _ in range(8):
        s = start_nodes(rig)
        r, out = start_runner(rig, count)
        drain(rig, r, count)
        if commands(rig) == list(range(count)) and len(rows(out)) == count:
            return r, out
        for p in rig.procs:
            p.cleanup()
        need(rig.until(lambda: rig.raw.get_subscription_count() == 0, 10), '舊 signer 未消失')
        rig.signed.clear(), rig.signed_t.clear(), rig.verified.clear(), rig.events.clear()
    need(False, '8 次都有啟動遺失，沒有取得有效對照')


# ---------- P1-17、P1-19、P1-20 ----------

def test_p1_17_benchmark_waits_for_match_before_publishing(rig):
    r, _ = runner_first(rig)
    need(drain(rig, r, 80), '命令流未開始或沒有停止')
    got = signed_commands(rig)
    lost = sorted(set(range(80)) - got)
    assert lost == [], f'signer 配對前就發佈，遺失 {len(lost)}/80 筆：{lost[:3]}..{lost[-1:]}'


def test_control_p1_17_nodes_first(rig):
    clean_run(rig)
    assert signed_commands(rig) == set(range(40))


def test_p1_19_benchmark_terminates_despite_loss(rig):
    r, out, lost = lose_some(rig)
    ended = rig.until(lambda: not r.alive(), 10)
    assert ended, f'遺失 {len(lost)} 筆，最後一筆命令後 10 s 仍未結束；CSV {len(rows(out))}/100 筆'


def test_control_p1_19_terminates_without_loss(rig):
    r, _ = clean_run(rig)
    assert rig.until(lambda: not r.alive(), 10)


def test_p1_20_csv_sequence_identifies_the_command(rig):
    r, out, _ = lose_some(rig)
    if r.alive():
        r.kill(signal.SIGINT)
    seqs = sorted(int(x['sequence']) for x in rows(out) if x['result_code'] == '0')
    real = commands(rig)
    need(real, '沒有命令通過')
    wrong = sorted(set(seqs) ^ set(real))
    assert seqs == real, f'CSV 的 OK 編號與實際通過的命令有 {len(wrong)} 個不同：{wrong[:3]}..{wrong[-1:]}'


def test_control_p1_20_without_loss(rig):
    _, out = clean_run(rig)
    assert sorted(int(x['sequence']) for x in rows(out)) == commands(rig)


# ---------- P1-18、P1-24 ----------

def run_with_signer_stall(rig, stall):
    s = start_nodes(rig)
    r, out = start_runner(rig, 100)            # 夠長，啟動遺失（P1-17）後仍有足夠樣本
    need(rig.until(lambda: len(signed_commands(rig)) >= 12, 40), '命令流未開始')
    if stall:
        s.send(signal.SIGSTOP)
        rig.spin(stall)
        s.send(signal.SIGCONT)
    need(drain(rig, r, 100), '命令流沒有停止')
    gap = max(b - a for a, b in zip(rig.signed_t, rig.signed_t[1:]))
    data = [x for x in rows(out) if x['result_code'] == '0']
    need(len(data) >= 30, f'CSV 只有 {len(data)}/100 筆')
    return data, gap


def test_p1_18_e2e_includes_time_before_signing(rig):
    data, gap = run_with_signer_stall(rig, 0.4)
    need(gap > 0.35, f'注入的停頓沒有生效：{gap:.3f} s')
    top = max(int(x['e2e_ns']) for x in data) / 1e6
    same = sum(x['e2e_ns'] == x['age_ns'] for x in data)
    assert same < len(data), f'{same}/{len(data)} 筆 e2e_ns 就是 age_ns，不含簽章前的時間'
    assert top >= 300, f'signer 停頓 400 ms，但 e2e_ns 最大只有 {top:.1f} ms'


def test_control_p1_18_no_stall(rig):
    data, gap = run_with_signer_stall(rig, 0)
    assert gap < 0.3
    assert all(int(x['e2e_ns']) > 0 for x in data)


def test_p1_24_sign_ns_is_measured(rig):
    data, _ = run_with_signer_stall(rig, 0)
    zero = sum(int(x['sign_ns']) == 0 for x in data)
    assert zero == 0, f'{zero}/{len(data)} 筆 sign_ns 為 0'


def test_control_p1_24_verify_ns_is_measured(rig):
    data, _ = run_with_signer_stall(rig, 0)
    assert all(int(x['verify_ns']) > 0 for x in data)


# ---------- P1-21 成功率 ----------

def success_rate(ok, failed, count=100):
    """以 --plot-only 執行產品腳本：送出 count 筆，其中 ok 筆成功、failed 筆驗證失敗，其餘遺失。"""
    d = tmpdir()
    head = 'run_id,mode,sequence,sign_ns,verify_ns,age_ns,e2e_ns,result_code\n'
    for mode, good, bad in (('plain', count, 0), ('app_sig', ok, failed)):
        body = [f'x,{mode},{i},0,1,1000000,1000000,0\n' for i in range(good)]
        body += [f'x,{mode},{good + i},0,1,1000000,0,4\n' for i in range(bad)]
        (d / f'{mode}.csv').write_text(head + ''.join(body))
    r = subprocess.run([sys.executable, REPO / 'scripts/run_and_plot_benchmark.py', '--plot-only', '--count', str(count),
                        '--plain-csv', d / 'plain.csv', '--app-sig-csv', d / 'app_sig.csv', '--output-dir', d],
                       env={**os.environ, 'PYTHONPATH': os.environ.get('PQC_PLOTLIBS', '/opt/plotlibs')},
                       capture_output=True, text=True)
    need(r.returncode == 0, r.stdout + r.stderr)
    line = next(x for x in (d / 'benchmark_summary.md').read_text().splitlines() if x.startswith('| app_sig'))
    return float(line.split('|')[7].strip().rstrip('%'))


def test_p1_21_lost_commands_reduce_success_rate():
    rate = success_rate(99, 0)
    assert rate == pytest.approx(99.0), f'送出 100 筆、記錄 99 筆，成功率寫成 {rate}%'


def test_control_p1_21_failed_and_complete():
    assert success_rate(100, 0) == 100.0
    assert success_rate(99, 1) == 99.0
