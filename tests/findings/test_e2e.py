"""端到端測試：啟動未修改的產品執行檔，以 DDS 互動。每個測試須在自己的 ROS_DOMAIN_ID 執行（見 run_all.py）。

命名與失敗分類同 test_component.py。
"""
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from geometry_msgs.msg import Twist
from rosgraph_msgs.msg import Clock

from lib import KEYS, PRIV, S, LocalSigner, need, qos, tmpdir, twist, write_store

HERE = Path(__file__).parent


def launch(rig):
    p = rig.run(['ros2', 'launch', 'ros2_pqc_bringup', 'app_sig.launch.py', f'keys_dir:={KEYS}', 'rate_hz:=10.0'])
    need(rig.until(lambda: len(rig.verified) >= 5, 30), 'launch 後沒有 verified 命令：' + p.text()[-500:])
    need(rig.until(lambda: 'verified[' in p.text(), 10), 'verified_cmd_echo 沒有輸出')
    return p


# ---------- P1-01 驗章鏈兩端 ----------

def test_p1_01_unauthenticated_node_cannot_command_downstream(rig):
    p = launch(rig)
    rogue = rig.n.create_publisher(Twist, '/cmd_vel/verified', qos(10))
    rig.until(lambda: rogue.get_subscription_count() >= 2, 5)
    end = time.monotonic() + 3
    while time.monotonic() < end:
        rig.raw.publish(twist(77))
        rogue.publish(twist(88))
        rig.spin(0.1)
    accepted = [t for t, x in (('/cmd_vel/raw', '77.000'), ('/cmd_vel/verified', '88.000')) if f'linear=({x}' in p.text()]
    assert accepted == [], f'沒有憑證的節點經由 {accepted} 使下游收到命令'


def test_control_p1_01_forged_signed_message_is_rejected(rig):
    rig.verifier()
    rig.verifier_up()
    m = LocalSigner().sign(77)
    m.signature = [7] * len(m.signature)
    assert rig.deliver(m) == ('SIG_INVALID', False)


# ---------- P1-02 只重啟 signer ----------

def send_ten(rig, base):
    for i in range(10):
        rig.raw.publish(twist(base + i))
        rig.spin(0.05)
    rig.until(lambda: all(rig.got(base + i) for i in range(10)), 2)
    return sum(rig.got(base + i) for i in range(10))


def run_session(rig):
    s, v = rig.chain_up()
    for i in range(100):
        rig.raw.publish(twist(1000 + i))
        rig.spin(0.01)
    need(rig.until(lambda: rig.got(1099), 5), '前置：第一段命令應抵達')
    return s, v


def verifier_hears_signer(rig):
    """signer_up 只證明測試節點看得到新 signer。這裡再等 verifier 對新 signer 的命令回覆 event，不論結果。"""
    n, end = len(rig.events), time.monotonic() + 20
    while len(rig.events) == n:
        need(time.monotonic() < end, 'verifier 沒有收到新 signer 的任何訊息')
        rig.warm -= 1
        rig.raw.publish(twist(rig.warm))
        rig.spin(0.05)
    rig.spin(0.3)


def test_p1_02_commands_accepted_after_signer_restart(rig):
    s, _ = run_session(rig)
    s.kill()
    rig.spin(0.3)                        # 舊 signer 的 event 先收完
    rig.signer()
    rig.signer_up()
    verifier_hears_signer(rig)
    n = send_ten(rig, 2000)
    assert n == 10, f'signer 重啟後 10 筆合法命令只有 {n} 筆被執行，最後 reason：{rig.events[-1].reason}'


def test_control_p1_02_both_restarted(rig):
    s, v = run_session(rig)
    s.kill()
    v.kill()
    rig.verifier()
    rig.verifier_up()
    rig.signer()
    rig.signer_up()
    verifier_hears_signer(rig)
    assert send_ten(rig, 2000) == 10


# ---------- P1-04 遠端切換 use_sim_time ----------

def test_p1_04_remote_use_sim_time_does_not_disable_ttl(rig):
    rig.verifier()
    rig.verifier_up()
    s = LocalSigner()
    need(rig.deliver(s.sign(1, offset_ns=-5 * S)) == ('EXPIRED', False), '前置：5 s 前的命令應為 EXPIRED')
    ok = rig.set_param('ros2_pqc_verifier', 'use_sim_time', True)
    code, forwarded = rig.deliver(s.sign(2, offset_ns=-5 * S))
    assert not forwarded, f'遠端設定 use_sim_time（successful={ok}）後，5 s 前的命令變成 {code}，' \
                          f'age_ns={rig.events[-1].age_ns}'


def max_stamp_lead(rig, clock_ahead_s):
    """持續送 raw 與 /clock 5 s，回傳簽章時間戳領先真實時間的最大秒數。"""
    clk = rig.n.create_publisher(Clock, '/clock', qos(10))
    n, end = len(rig.signed), time.monotonic() + 5
    while time.monotonic() < end:
        c = Clock()
        c.clock.sec = int(time.time()) + clock_ahead_s
        clk.publish(c)
        rig.raw.publish(twist(3))
        rig.spin(0.05)
    return max((m.source_stamp.sec - time.time() for m in rig.signed[n:]), default=0)


def test_p1_04_remote_use_sim_time_does_not_yield_future_signature(rig):
    rig.signer()
    rig.signer_up()
    ok = rig.set_param('ros2_pqc_signer', 'use_sim_time', True)
    lead = max_stamp_lead(rig, 365 * 86400)
    assert lead < 60, f'遠端設定 use_sim_time（successful={ok}）後，取得時間戳在未來 {lead / 86400:.0f} 天的合法簽章'


def test_control_p1_04_clock_topic_alone_has_no_effect(rig):
    rig.signer()
    rig.signer_up()
    n = len(rig.signed)
    assert max_stamp_lead(rig, 365 * 86400) < 60
    assert len(rig.signed) > n


# ---------- P1-07 verifier 重啟後重放 ----------

def accept_then_restart(rig):
    v = rig.verifier(max_ttl_ms=20000)
    rig.verifier_up()
    m = LocalSigner(ttl_ms=20000).sign(5)    # 放寬 TTL 與上限（P1-25），排除「就緒前已過期」的時序影響
    need(rig.deliver(m) == ('OK', True), '前置：第一次應被接受')
    v.kill()
    rig.verifier(max_ttl_ms=20000)
    rig.verifier_up()
    return m


def test_p1_07_executed_command_not_replayable_after_verifier_restart(rig):
    m = accept_then_restart(rig)
    code, forwarded = rig.deliver(m)
    assert not forwarded, f'已執行的命令在 verifier 重啟後再次執行：{code}，age_ns={rig.events[-1].age_ns}'


def test_control_p1_07_replay_without_restart_and_fresh_after_restart(rig):
    m = accept_then_restart(rig)
    fresh = LocalSigner().sign(6)
    assert rig.deliver(fresh) == ('OK', True)
    assert rig.deliver(fresh) == ('REPLAY', False)
    assert m.command.linear.x == 5


# ---------- P1-09 停用金鑰 ----------

def test_p1_09_disabled_key_stops_working_without_restart(rig):
    st = write_store(tmpdir() / 'trust_store.yaml', {})
    rig.verifier(trust_store_path=st)
    rig.verifier_up()
    s = LocalSigner()
    need(rig.deliver(s.sign())[0] == 'OK', '前置：停用前應為 OK')
    write_store(st, {'enabled': False})
    codes = []
    for _ in range(6):                       # 給重新載入 3 s
        rig.spin(0.5)
        codes.append(rig.deliver(s.sign())[0])
    assert codes[-1] != 'OK', f'trust store 改為 enabled: false 後 3 s 內的結果：{codes}'


def test_p1_09_trust_store_path_change_is_applied_or_refused(rig):
    d = tmpdir()
    rig.verifier(trust_store_path=write_store(d / 'a.yaml', {}))
    rig.verifier_up()
    s = LocalSigner()
    need(rig.deliver(s.sign())[0] == 'OK', '前置：更換前應為 OK')
    ok = rig.set_param('ros2_pqc_verifier', 'trust_store_path', str(write_store(d / 'b.yaml', {'enabled': False})))
    rig.spin(1)
    code = rig.deliver(s.sign())[0]
    assert not ok or code != 'OK', f'更換 trust_store_path 回報成功，但舊 store 仍生效：{code}'


def test_control_p1_09_disabled_key_after_restart(rig):
    st = write_store(tmpdir() / 'trust_store.yaml', {'enabled': False})
    rig.verifier(trust_store_path=st)
    rig.verifier_up()
    assert rig.deliver(LocalSigner().sign()) == ('KEY_NOT_TRUSTED', False)


# ---------- P1-15 灌送 ----------

def delivered_under(rig, flood):
    rig.chain_up()
    for sub in rig.listeners:                # 避免旁聽者自己成為瓶頸
        rig.n.destroy_subscription(sub)
    if flood:
        f = rig.run([sys.executable, HERE / 'flood.py'])
        need(rig.until(lambda: 'sent=' in f.text(), 15), 'flooder 未啟動')
        rig.spin(1)
    for i in range(20):
        rig.raw.publish(twist(100 + i))
        rig.spin(0.1)
    rig.until(lambda: all(rig.got(100 + i) for i in range(20)), 3)
    rate = f.text().strip().splitlines()[-1] if flood else ''
    return sum(rig.got(100 + i) for i in range(20)), rate


def test_p1_15_legitimate_commands_survive_flood(rig):
    n, rate = delivered_under(rig, True)
    assert n >= 18, f'灌送錯誤 digest（{rate}）時，10 Hz 合法命令只送達 {n}/20'


def test_control_p1_15_no_flood(rig):
    assert delivered_under(rig, False)[0] == 20


# ---------- P1-16 signer 之前的延遲 ----------

def stall_signer(rig, sec):
    s, _ = rig.chain_up()
    s.send(signal.SIGSTOP)
    t0 = time.monotonic()
    rig.raw.publish(twist(50))
    rig.spin(sec)
    s.send(signal.SIGCONT)
    rig.deliver_raw(51, timeout=15)          # 較新的命令抵達後，才判斷舊命令的下場
    return time.monotonic() - t0


def test_p1_16_command_older_than_ttl_before_signing_is_not_executed(rig):
    age = stall_signer(rig, 1.5)
    ev = {m.sequence: e.age_ns for m in rig.signed if m.command.linear.x == 50 for e in rig.events if e.sequence == m.sequence}
    assert not rig.got(50), f'操作端 {age:.1f} s 前發出的命令（TTL 500 ms）仍被執行，回報 age_ns={list(ev.values())}'


def test_control_p1_16_short_stall(rig):
    stall_signer(rig, 0.1)
    assert rig.got(50)


# ---------- P1-28 兩個 verifier ----------

def executions(rig, verifiers):
    for i in range(verifiers):
        rig.verifier_up(i + 1, proc=rig.verifier())   # 後啟動者若拒絕執行，也算符合期望
    s = LocalSigner()
    for i in range(10):
        rig.inject.publish(s.sign(i))
        rig.spin(0.05)
    rig.spin(0.5)
    return len(rig.verified)


def test_p1_28_command_executed_once_with_two_verifiers(rig):
    n = executions(rig, 2)
    assert n == 10, f'送出 10 筆命令，/cmd_vel/verified 收到 {n} 筆'


def test_control_p1_28_single_verifier(rig):
    assert executions(rig, 1) == 10


# ---------- P1-30 啟動時缺檔 ----------

def test_p1_30_verifier_recovers_or_exits_when_store_missing_at_start(rig):
    st = tmpdir() / 'trust_store.yaml'
    v = rig.verifier(trust_store_path=st)
    code = '已結束'
    if rig.verifier_up(proc=v):
        write_store(st, {})
        s, end = LocalSigner(), time.monotonic() + 5
        while v.alive() and code != 'OK' and time.monotonic() < end:
            code = rig.deliver(s.sign())[0]
            rig.spin(0.3)
    assert not v.alive() or code == 'OK', f'trust store 恢復 5 s 後，verifier 仍存活但回應 {code}'


def test_p1_30_signer_recovers_or_exits_when_key_missing_at_start(rig):
    key = tmpdir() / 'priv.key'
    s = rig.signer(private_key_path=key)
    rig.until(lambda: not s.alive() or 'Failed to initialize' in s.text(), 10)
    need(rig.until(lambda: not s.alive() or rig.raw.get_subscription_count() >= 1, 10), 'signer 未配對')
    if s.alive():
        key.write_bytes(PRIV.read_bytes())
        key.chmod(0o600)
        end = time.monotonic() + 5
        while s.alive() and not rig.signed and time.monotonic() < end:
            rig.raw.publish(twist(1))
            rig.spin(0.2)
    assert not s.alive() or rig.signed, '私鑰恢復 5 s 後，signer 仍存活但不簽章'


def test_control_p1_30_files_present_at_start(rig):
    rig.chain_up()
    assert rig.got(-1.0)


# ---------- P1-31 signer 死亡 ----------

def after_signer(rig, sig):
    """對 launch 啟動的 signer 送出訊號，回傳其後 6 s 內的 verified（略去前 0.5 s 的在途訊息）。"""
    p = launch(rig)
    pid = subprocess.run(['pgrep', '-P', str(p.p.pid), '-f', 'signer_node'], capture_output=True, text=True).stdout.split()
    need(len(pid) == 1, f'找不到 launch 的 signer：{pid}')
    if sig:
        subprocess.run(['kill', f'-{sig}', pid[0]], check=True)
    rig.spin(0.5)
    n = len(rig.verified)
    rig.spin(6)
    return rig.verified[n:], rig.verified[n - 1]


def test_p1_31_downstream_is_stopped_or_resumed_after_signer_crash(rig):
    after, last = after_signer(rig, 'KILL')
    assert after or last == Twist(), f'signer 死亡後 6 s 沒有重生，也沒有停止命令；' \
                                     f'最後一筆 linear.x={last.linear.x} angular.z={last.angular.z:.3f}'


def test_control_p1_31_signer_alive(rig):
    assert len(after_signer(rig, None)[0]) > 30


# ---------- P1-36 檔案權限 ----------

def loose(src):
    d = tmpdir()
    f = d / src.name
    f.write_bytes(src.read_bytes())
    f.chmod(0o777)
    return f


WARNED = re.compile(r'\[(WARN|ERROR|FATAL)\]')


def test_p1_36_signer_warns_or_refuses_loose_private_key(rig):
    s = rig.signer(private_key_path=loose(PRIV))
    rig.until(lambda: not s.alive() or rig.raw.get_subscription_count() >= 1, 10)
    rig.spin(1)
    assert not s.alive() or WARNED.search(s.text()), f'0777 的私鑰照常載入，日誌為 {s.text()!r}'


def test_p1_36_verifier_warns_or_refuses_loose_trust_store(rig):
    st = write_store(tmpdir() / 'trust_store.yaml', {})
    st.chmod(0o777)
    v = rig.verifier(trust_store_path=st)
    rig.verifier_up(proc=v)
    assert not v.alive() or WARNED.search(v.text()), f'0777 的 trust store 照常載入，日誌為 {v.text()!r}'


def test_control_p1_36_errors_are_visible_in_log(rig):
    s = rig.signer(private_key_path='/nonexistent')
    assert rig.until(lambda: WARNED.search(s.text()), 10)


# ---------- P1-40 結束訊號（只測可寫成行為的部分） ----------

@pytest.mark.parametrize('kind', ['signer', 'verifier'])
def test_p1_40_sigterm_is_a_clean_exit(rig, kind):
    p = getattr(rig, kind)()
    rig.verifier_up() if kind == 'verifier' else rig.signer_up()
    rc = p.kill(signal.SIGTERM)
    assert rc in (0, -signal.SIGTERM, 128 + signal.SIGTERM), \
        f'{kind} 收到 SIGTERM 後離開碼為 {rc}：{p.text().strip().splitlines()[-1:]}'


def test_control_p1_40_sigint_is_a_clean_exit(rig):
    p = rig.verifier()
    rig.verifier_up()
    assert p.kill(signal.SIGINT) == 0
