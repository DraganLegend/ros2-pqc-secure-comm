"""修正時自行採用的規則。規格原本沒有定義的行為，都在這裡各有一個測試。工具沿用 tests/findings/lib.py。"""
import os
import time

import pytest
import yaml
from lib import MS, PRIV, SRC, S, LocalSigner, LocalVerifier, need, tmpdir, write_store
from ros2_pqc_crypto.errors import KeyStoreError
from ros2_pqc_crypto.generate_demo_keys import generate_demo_keys


def tick(verifier):
    """執行一次每秒的檢查。lib.py 換上的記錄器沒有 topic_name，這裡補上一個沒有人使用的名稱。"""
    verifier.node._verified_publisher.topic_name = '/unused'
    verifier.node._housekeeping()
    writer = getattr(verifier.node, '_clock_writer', None)
    if writer:
        writer.join()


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
    """反駁 2，刻意維持的代價：無法分辨哪個時間才對，所以不放行。刪除狀態檔並重啟 verifier 可立即恢復。"""
    v, s = LocalVerifier(), LocalSigner()
    v.node.clk.offset = 5 * S
    tick(v)
    v.node.clk.offset = 0
    assert v.feed(s.sign(1)).code == 'EXPIRED'
    assert LocalVerifier().feed(s.sign(2)).code == 'EXPIRED'         # 狀態檔記得較晚的時間
    v.node._clock_state_path.unlink()
    assert LocalVerifier().feed(s.sign(3)).code == 'OK'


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


# ---------- P1-25、P1-26 TTL 上限與發佈前檢查 ----------

def test_ttl_is_capped_by_the_verifier():
    """上限取代較長的 ttl_ms，不會拒絕整筆命令；較短的 ttl_ms 仍以自己的值為準。"""
    for params, ttl_ms, limit_ms in (({}, 60000, 1000), ({}, 500, 500), (dict(max_ttl_ms=3000), 60000, 3000)):
        for late_ms, want in ((limit_ms - 100, 'OK'), (limit_ms + 100, 'EXPIRED')):
            v, s = LocalVerifier(**params), LocalSigner(ttl_ms=ttl_ms)
            assert v.feed(s.sign(1), offset_ns=late_ms * MS).code == want, (params, ttl_ms, late_ms)


def test_command_that_expired_during_verification_does_not_use_its_sequence():
    v, s = LocalVerifier(), LocalSigner()
    m, verify = s.sign(1), v.node._backend.verify

    def slow(*args):
        v.node.clk.offset += 2 * S
        return verify(*args)
    v.node._backend.verify = slow
    r = v.feed(m)
    assert r.code == 'EXPIRED' and not r.forwarded
    assert int(r.event.reason.split()[2]) >= 2 * S > r.event.age_ns      # age_ns 仍是收到時的值
    v.node._backend.verify = verify
    v.node._clock_offset_ns = v.node._not_before_ns = 0          # 清除模擬停頓留下的時鐘紀錄
    assert v.feed(m).code == 'OK'


# ---------- P1-30 啟動時缺檔 ----------

def test_missing_store_trusts_nothing_until_it_appears():
    path = tmpdir() / 'store.yaml'
    v, s = LocalVerifier(trust_store_path=path), LocalSigner()
    assert v.feed(s.sign(1)).code == 'KEY_NOT_TRUSTED'
    write_store(path, {})
    tick(v)
    assert v.feed(s.sign(2)).code == 'OK'


def test_signer_ignores_a_truncated_key_and_retries():
    path = tmpdir() / 'priv.key'
    path.write_bytes(PRIV.read_bytes()[:100])
    s = LocalSigner(private_key_path=path)
    assert s.sign(1) is None
    path.write_bytes(PRIV.read_bytes())
    s.node._load_private_key()
    assert LocalVerifier().feed(s.sign(2)).code == 'OK'


# ---------- P1-34、P1-35 事件內容 ----------

def test_trusted_identity_is_reported_unchanged():
    path = write_store(tmpdir() / 'store.yaml', dict(source_id='robot é 1', key_id='k' * 256))
    r = LocalVerifier(trust_store_path=path).feed(LocalSigner(source_id='robot é 1', key_id='k' * 256).sign(1))
    assert (r.code, r.event.source_id, r.event.key_id) == ('OK', 'robot é 1', 'k' * 256)


def test_shortened_identity_cannot_pass_for_a_trusted_one():
    """被截短的名稱以 … 結尾，不會和 256 字元的合法名稱相同。"""
    m = LocalSigner().sign(1)
    m.source_id = 'k' * 257
    r = LocalVerifier().feed(m)
    assert r.code == 'KEY_NOT_TRUSTED' and r.event.source_id == 'k' * 255 + '…'


# ---------- P1-37 金鑰工具 ----------

def keygen(d, key_id):
    generate_demo_keys(keys_dir=d, source_id=SRC, key_id=key_id, overwrite=True)


def trusted(d):
    return [(e['source_id'], e['key_id']) for e in yaml.safe_load((d / 'trust/trust_store.yaml').read_text())['trusted_keys']]


def test_new_key_id_removes_only_entries_whose_key_file_was_replaced():
    """公鑰檔名固定。若留下指向同一檔案的舊項目，新私鑰就能以舊身分簽章。"""
    d = tmpdir()
    keygen(d, 'k1')
    other = d / 'trust/other.key'
    other.write_bytes((d / 'trust/demo_source_mldsa44_pub.key').read_bytes())
    store = d / 'trust/trust_store.yaml'
    payload = yaml.safe_load(store.read_text())
    payload['trusted_keys'].append(dict(source_id='robot_b', key_id='b1', sig_scheme='ML_DSA_44',
                                        public_key_path='other.key', enabled=False))
    store.write_text(yaml.safe_dump(payload))
    keygen(d, 'k2')
    assert trusted(d) == [('robot_b', 'b1'), (SRC, 'k2')]
    assert not yaml.safe_load(store.read_text())['trusted_keys'][0]['enabled']


def test_invalid_store_is_not_overwritten():
    d = tmpdir()
    keygen(d, 'k1')
    store, private = d / 'trust/trust_store.yaml', d / 'signer/mldsa44_private.key'
    store.write_text('trusted_keys: [')
    before = private.read_bytes()
    with pytest.raises(KeyStoreError):
        keygen(d, 'k2')
    assert store.read_text() == 'trusted_keys: [' and private.read_bytes() == before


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


# ---------- P1-03 clock_state_path（預設開啟） ----------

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


@pytest.mark.parametrize('content', [b'', b'not a number', bytes(19), b'9' * 400, b'179808', b'-179808500000000000'],
                         ids=['empty', 'text', 'nul', 'huge', 'truncated', 'negative'])
def test_damaged_clock_state_is_reported_and_does_not_stop_the_node(content, capfd):
    state = tmpdir() / 'clock'
    state.write_bytes(content)
    v = LocalVerifier(clock_state_path=state)
    assert v.feed(LocalSigner().sign(1)).code == 'OK'
    assert 'Ignoring clock state' in capfd.readouterr().err
    tick(v)
    assert len(state.read_text()) == 19                      # 下一次存檔就恢復


def test_clock_state_survives_a_clock_near_the_epoch():
    """沒有時鐘電池的主機可能從 1970 年開始，寫出的檔案仍要能讀回。"""
    v = LocalVerifier()
    v.node.clk.offset = -time.time_ns() + 100 * S
    v.node._not_before_ns = 0
    v.node._save_clock_state()
    v.node._clock_writer.join()
    assert int(v.node._clock_state_path.read_text()) < 200 * S
    assert LocalVerifier().feed(LocalSigner().sign(1)).code == 'OK'


def test_clock_state_is_saved_by_default():
    """預設設定下，停機期間時鐘倒退也不會讓舊命令重新有效。"""
    v, s = LocalVerifier(), LocalSigner()
    old = s.sign(1)
    v.node.clk.offset = 60 * S                               # 一分鐘後停機
    tick(v)
    assert str(v.node._clock_state_path).startswith(os.environ['ROS_HOME'])
    assert LocalVerifier().feed(old).code == 'EXPIRED'       # 時鐘回到一分鐘前


def test_clock_state_can_be_turned_off():
    for params in (dict(clock_state_path='""'), dict(use_sim_time=True)):
        assert LocalVerifier(**params).node._clock_state_path is None


def test_slow_storage_does_not_delay_the_node(monkeypatch):
    v = LocalVerifier()
    real = os.fsync
    monkeypatch.setattr(os, 'fsync', lambda fd: (time.sleep(1), real(fd)))
    v.node._verified_publisher.topic_name = '/unused'
    start = time.monotonic()
    v.node._housekeeping()
    v.node._housekeeping()                                   # 前一次尚未寫完，不可再開第二個
    assert time.monotonic() - start < 0.5
    v.node._clock_writer.join()
    assert v.node._clock_state_path.exists()


# ---------- 一對多 ----------

def test_group_command_runs_once_on_every_robot():
    robots = [LocalVerifier(command_scope='fleet', robot_id=r) for r in ('robot1', 'robot2')]
    m = LocalSigner(command_scope='fleet').sign(1)
    assert [v.feed(m).code for v in robots] == ['OK', 'OK']
    assert [v.feed(m).code for v in robots] == ['REPLAY', 'REPLAY']


def test_group_command_withheld_from_one_robot_expires():
    """跨機器人重放：同群組的另一台原本就該執行，所以只受過期限制。"""
    a, b = (LocalVerifier(command_scope='fleet', robot_id=r) for r in ('robot1', 'robot2'))
    m = LocalSigner(command_scope='fleet').sign(1)
    need(a.feed(m).code == 'OK', '前置：第一台接受')
    assert b.feed(m, offset_ns=S).code == 'EXPIRED'


@pytest.mark.parametrize('signer,verifier', [
    (dict(command_scope='fleet_a'), dict(command_scope='fleet_b')),
    (dict(topic_name='/robot1/cmd_vel/raw'), dict(topic_name='/robot2/cmd_vel/raw')),
    (dict(command_scope='robot1'), dict(command_scope='fleet', robot_id='robot1')),
])
def test_command_for_others_is_refused_despite_a_shared_key(signer, verifier):
    v = LocalVerifier(**verifier)
    need(LocalVerifier(**signer).feed(LocalSigner(**signer).sign(1)).code == 'OK', '前置：目標接受')
    assert v.feed(LocalSigner(**signer).sign(1)).code == 'DIGEST_MISMATCH'


@pytest.mark.parametrize('ns,params,name', [
    (None, {}, '/cmd_vel/verified'),
    (None, dict(robot_id='robot1'), '/robot1/cmd_vel/verified'),
    ('/robot1', {}, '/robot1/cmd_vel/verified'),
    ('/fleet', dict(robot_id='robot1'), '/robot1/cmd_vel/verified'),
])
def test_output_topic(ns, params, name):
    assert LocalVerifier(ns=ns, **params).node._verified_topic_name == name
