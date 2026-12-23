"""修正時自行採用的規則。規格原本沒有定義的行為，都在這裡各有一個測試。工具沿用 tests/findings/lib.py。"""
import os
import time

from lib import MS, S, LocalSigner, LocalVerifier, need, tmpdir, write_store


def tick(verifier):
    """執行一次每秒的檢查。lib.py 換上的記錄器沒有 topic_name，這裡補上一個沒有人使用的名稱。"""
    verifier.node._verified_publisher.topic_name = '/unused'
    verifier.node._housekeeping()


# ---------- P1-03 時鐘倒退 ----------

def test_commands_resume_after_clock_catches_up():
    v, s = LocalVerifier(), LocalSigner()
    need(v.feed(s.sign(1)).code == 'OK', '前置：正常命令')
    assert v.feed(s.sign(2, offset_ns=-3 * S), offset_ns=-3 * S).code == 'EXPIRED'      # 倒退 3 s，暫停接受
    assert v.feed(s.sign(3, offset_ns=S), offset_ns=S).code == 'OK'                      # 超過倒退前的時間後恢復


def test_small_clock_correction_is_tolerated():
    v, s = LocalVerifier(), LocalSigner()
    v.feed(s.sign(1))
    time.sleep(0.1)
    assert v.feed(s.sign(2, offset_ns=-50 * MS), offset_ns=-50 * MS).code == 'OK'


def test_clock_step_is_noticed_without_traffic():
    v = LocalVerifier()
    v.node.clk.offset = -3 * S
    tick(v)
    assert v.node._not_before_ns > time.time_ns() - S


def at_later_mono(verifier, elapsed_ns):
    """讓單調時鐘前進 elapsed_ns，等同真的等了那麼久。"""
    real = verifier.node._monotonic_ns
    verifier.node._monotonic_ns = lambda: real() + elapsed_ns


def test_command_from_fast_signer_is_not_revived_by_clock_step():
    """反駁 5：signer 快 80 ms（容許範圍內），扣住的命令不會因 verifier 時鐘倒退而重新有效。"""
    v, s = LocalVerifier(), LocalSigner()
    held = s.sign(1, offset_ns=80 * MS)
    v.node.clk.offset = -3 * S
    tick(v)                                         # 扣留期間時鐘倒退 3 s
    at_later_mono(v, 3 * S)
    assert v.feed(held, offset_ns=0).code == 'EXPIRED'      # 3 s 後，系統時鐘又走到簽章時間


def test_verifier_clock_excursion_stops_until_caught_up_or_restarted():
    """反駁 2，刻意維持的代價：無法分辨哪個時間才對，所以不放行。重啟 verifier 可立即恢復。"""
    v, s = LocalVerifier(), LocalSigner()
    v.node.clk.offset = 5 * S
    tick(v)
    v.node.clk.offset = 0
    assert v.feed(s.sign(1)).code == 'EXPIRED'
    assert LocalVerifier().feed(s.sign(2)).code == 'OK'


# ---------- P1-03 signer 時鐘超前 ----------

def test_future_command_cannot_be_replayed_when_its_time_comes():
    """反駁 4：因時間在未來而被拒的命令，之後重送也不會執行。signer 時鐘校正後，新命令立即可用。"""
    v, s = LocalVerifier(), LocalSigner()
    early = [s.sign(i, offset_ns=6 * S) for i in range(3)]
    assert [v.feed(m).code for m in early] == ['EXPIRED'] * 3
    assert v.feed(s.sign(9)).code == 'OK'
    at_later_mono(v, 6 * S)
    assert [v.feed(m, offset_ns=6 * S).code for m in early] == ['REPLAY'] * 3


def test_future_command_cannot_be_replayed_without_newer_traffic():
    """反駁 4：即使之後沒有任何新命令，也不能重送。"""
    v, s = LocalVerifier(), LocalSigner()
    early = s.sign(1, offset_ns=6 * S)
    assert v.feed(early).code == 'EXPIRED'
    at_later_mono(v, 6 * S)
    assert v.feed(early, offset_ns=6 * S).code == 'REPLAY'


def test_signer_restart_after_excursion_needs_a_new_key_id():
    """反駁 3，刻意維持的代價：signer 時鐘曾超前，校正後又重啟，舊 key_id 要等時間追上。換 key_id 可立即恢復。"""
    path = write_store(tmpdir() / 'store.yaml', {}, dict(key_id='k2'))
    v, s = LocalVerifier(trust_store_path=path), LocalSigner()
    v.feed(s.sign(1, offset_ns=6 * S))
    assert v.feed(LocalSigner().sign(2)).code == 'REPLAY'
    assert v.feed(LocalSigner(key_id='k2').sign(3)).code == 'OK'


# ---------- P1-16 commander 時鐘 ----------

def test_raw_command_older_than_ttl_is_not_signed():
    """反駁 1，刻意維持的代價：commander 時鐘慢超過 ttl_ms 與延遲無法分辨，都不簽。"""
    s = LocalSigner()
    s.node._raw_stamp_ns = time.time_ns() - 600 * MS
    assert s.sign(1) is None
    s.node._raw_stamp_ns = time.time_ns() - 100 * MS
    assert s.sign(2) is not None


# ---------- P1-02、P1-08 signer 序號 ----------

def test_signer_sequence_increases_when_its_clock_goes_back():
    s = LocalSigner()
    seqs = [s.sign(1, offset_ns=o).sequence for o in (0, -5 * S, -10 * S, 0)]
    assert seqs == sorted(set(seqs))
    assert abs(seqs[0] - time.time_ns()) < 60 * S


# ---------- P1-06 command_scope ----------

def feed_between(signer_args, verifier_args):
    v = LocalVerifier(**verifier_args)
    return v.feed(LocalSigner(**signer_args).sign(1)).code


def test_explicit_scope_connects_different_namespaces():
    assert feed_between(dict(ns='/cloud', command_scope='/robot_a'), dict(ns='/robot_a')) == 'OK'


def test_scope_mismatch_is_rejected():
    assert feed_between(dict(command_scope='/robot_a'), dict(command_scope='/robot_b')) == 'DIGEST_MISMATCH'
    assert feed_between(dict(), dict(ns='/robot_a')) == 'DIGEST_MISMATCH'


def test_root_namespace_keeps_the_documented_encoding():
    """沒有 namespace 時，被簽的 topic 名仍是 /cmd_vel/raw，與修正前的編碼相同。"""
    assert LocalSigner().node._signed_topic_name == LocalVerifier().node._signed_topic_name == '/cmd_vel/raw'


# ---------- P1-09 trust store ----------

def test_broken_trust_store_fails_closed_and_recovers():
    path = write_store(tmpdir() / 'store.yaml', {})
    v, s = LocalVerifier(trust_store_path=path), LocalSigner()
    need(v.feed(s.sign(1)).code == 'OK', '前置：正常命令')
    good = path.read_text()
    for bad in ('trusted_keys: [', good.replace('enabled: true', 'enabled: "yes"'), None):
        path.unlink() if bad is None else path.write_text(bad)
        tick(v)
        assert v.feed(s.sign(2)).code == 'KEY_NOT_TRUSTED'
        path.write_text(good)
        os.utime(path, ns=(time.time_ns(), time.time_ns()))
        tick(v)
        assert v.feed(s.sign(3)).code == 'OK'


def test_reload_does_not_reset_replay_protection():
    path = write_store(tmpdir() / 'store.yaml', {})
    v, s = LocalVerifier(trust_store_path=path), LocalSigner()
    m = s.sign(1)
    need(v.feed(m).code == 'OK', '前置：正常命令')
    path.write_text(path.read_text() + '\n')
    tick(v)
    assert v.feed(m).code == 'REPLAY'


# ---------- P1-03 clock_state_path（預設關閉） ----------

def test_clock_state_rejects_commands_until_the_previous_time():
    state = tmpdir() / 'clock'
    v = LocalVerifier(clock_state_path=state)
    tick(v)
    assert abs(int(state.read_text()) - time.time_ns()) < 5 * S
    state.write_text(str(time.time_ns() + 60 * S))          # 等同重啟期間時鐘倒退 60 s
    v, s = LocalVerifier(clock_state_path=state), LocalSigner()
    assert v.feed(s.sign(1)).code == 'EXPIRED'
    tick(v)
    assert int(state.read_text()) > time.time_ns() + 50 * S  # 不會把記錄改回較早的時間
    assert v.feed(s.sign(2, offset_ns=61 * S), offset_ns=61 * S).code == 'OK'


def test_clock_state_covers_a_signer_that_runs_ahead():
    state = tmpdir() / 'clock'
    v = LocalVerifier(clock_state_path=state)
    now = time.time_ns()
    tick(v)
    assert int(state.read_text()) >= now + 100 * MS


def test_clock_state_garbage_does_not_stop_the_node():
    state = tmpdir() / 'clock'
    state.write_text('not a number')
    assert LocalVerifier(clock_state_path=state).feed(LocalSigner().sign(1)).code == 'OK'
