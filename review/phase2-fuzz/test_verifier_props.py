"""決策邏輯層：未修改的 VerifierNode callback，加上可控時鐘與記錄用 publisher（不經 DDS）。"""
import pytest
from hypothesis import assume, given, strategies as st
from rclpy.node import Node

import spec
from harness import Bench, check, to_ros
from ops import MUTATIONS, T0, Op, build, mutate, new_stats, run_sequence
from ros2_pqc_crypto.replay_window import ReplayWindow
from spec import SKEW_NS, U32, U64, Msg, replace
from strategies import cmd, finite_cmd, n, ops, text, u8, u32, u64

STATS = new_stats()


@pytest.fixture(scope='module')
def bench():
    yield Bench()
    print('\nresult code 分布:', dict(STATS))


@n(600)
@given(seq=ops(), window=st.sampled_from([1, 2, 3, 64]))
def test_sequences_match_reference_model(bench, seq, window):
    """V1 任意訊息序列的每個判定、事件與發佈內容都符合參考模型；移除被拒訊息不影響其餘結果。"""
    run_sequence(bench, seq, window, STATS)


@n(1500)
@given(who=st.sampled_from([0, 1, 2]), seq=u64, cmd=finite_cmd, ttl=u32,
       mutation=st.sampled_from(MUTATIONS[1:-1]), arg=st.integers(0, 2**67))
def test_any_single_field_change_is_rejected(bench, who, seq, cmd, ttl, mutation, arg):
    """V2 單一受保護欄位在簽章後被改，一定不發佈；之後的原訊息仍被接受（沒有推進視窗）。"""
    bench.reset()
    op = Op(who=who, seq=seq, cmd=cmd, ttl=ttl, mutation=mutation, arg=arg)
    original = build(replace(op, mutation='none'), bench.keys, T0, [])
    changed = (build(op, bench.keys, T0, []) if mutation.startswith('wrong') else
               mutate(original, op, bench.keys.identities(), None))
    assert changed != original
    event, verified = bench.feed(to_ros(changed), T0)
    assert not event.ok and not verified
    event, verified = bench.feed(to_ros(original), T0)
    assert event.ok and verified == [original.cmd]


@n(1500)
@given(m=st.builds(Msg, cmd=cmd, sec=st.integers(-2**31, 2**31 - 1), nsec=u32, seq=u64, ttl=u32,
                   source=st.one_of(text, st.just('A0000')), key=st.one_of(text, st.just('k1')),
                   version=st.one_of(st.just(1), u8), schema=st.one_of(st.just(spec.SCHEMA), text),
                   sig_scheme=st.one_of(st.just(1), u8), hash_scheme=st.one_of(st.just(1), u8),
                   digest=st.binary(max_size=80), signature=st.binary(max_size=3000), frame=text),
       right_digest=st.booleans())
def test_arbitrary_unsigned_message_never_published(bench, m, right_digest):
    """V3 沒有私鑰的任意訊息（digest 可自行算對）一律拒絕、恰好一個事件、不拋例外，之後仍能處理合法訊息。"""
    model = bench.reset()
    if right_digest and m.stamp_ns >= 0:
        m = replace(m, digest=spec.msg_digest(m))
    event, verified = bench.feed(to_ros(m), T0)
    check(m, model.step(m, T0), event, verified, T0)
    assert not event.ok
    good = build(Op(seq=m.seq), bench.keys, T0, [])
    assert bench.feed(to_ros(good), T0)[0].ok


@n(1500)
@given(ttl=u32, delta=st.one_of(st.integers(-2, 2), st.integers(-10**12, 10**12)))
def test_ttl_boundary(bench, ttl, delta):
    """V4 age 等於 ttl_ms 與 max_ttl_ms 中較小者時接受，多 1 ns 拒絕（P1-25）。"""
    bench.reset()
    age = min(ttl, spec.MAX_TTL) * 10**6 + delta
    assume(0 <= age <= T0)
    event, _ = bench.feed(to_ros(build(Op(ttl=ttl, age=age), bench.keys, T0, [])), T0)
    assert event.result_code == (spec.EXPIRED if delta > 0 else spec.OK)


@n(1500)
@given(ttl=u32, delta=st.one_of(st.integers(-2, 2), st.integers(-SKEW_NS, 10**12)))
def test_future_skew_boundary(bench, ttl, delta):
    """V8 時間戳領先剛好 100 ms 接受，多 1 ns 就以 EXPIRED 拒絕，與 ttl 無關（P1-03）。"""
    bench.reset()
    event, _ = bench.feed(to_ros(build(Op(ttl=ttl, age=-SKEW_NS - delta), bench.keys, T0, [])), T0)
    assert event.result_code == (spec.EXPIRED if delta > 0 else spec.OK)


@n(1500)
@given(delta=st.one_of(st.integers(-2, 2), st.integers(-10**12, 10**12)))
def test_ready_barrier(bench, delta):
    """V9 時間戳等於或早於就緒時刻的合法簽章一律 EXPIRED，晚 1 ns 就接受（P1-07）。"""
    bench.reset()
    bench.node._not_before_ns = T0
    now = T0 + max(delta, 0)
    event, _ = bench.feed(to_ros(build(Op(ttl=U32, age=now - T0 - delta), bench.keys, now, [])), now)
    assert event.result_code == (spec.OK if delta > 0 else spec.EXPIRED)


@n(400)
@given(ttl=st.integers(0, 2000), lead=st.one_of(st.sampled_from([0, SKEW_NS]), st.integers(0, SKEW_NS)), path=st.lists(st.one_of(
    st.tuples(st.integers(0, 3 * 10**9), st.sampled_from([0, -SKEW_NS, SKEW_NS])),
    st.tuples(st.integers(0, 3 * 10**9), st.integers(-10**10, 10**10)),
    # 倒退量剛好抵銷經過的時間：扣住的命令看起來又是新的
    st.tuples(st.integers(0, 3 * 10**9), st.integers(0, 10**9)).map(lambda p: (p[0], p[1] - p[0]))), min_size=2, max_size=8))
def test_clock_steps_never_extend_lifetime(bench, ttl, lead, path):
    """V10 系統時鐘任意跳動時，扣住的命令在簽章後實際經過 ttl + 100 ms + signer 的領先量
    （最多 100 ms）就不再被接受（P1-03）。不使用參考模型。"""
    bench.reset()
    bench.node._clock_offset_ns = T0
    mono, offset, held = 0, T0, []
    for i, (elapsed, jump) in enumerate(path):
        mono, offset = mono + elapsed, offset + jump
        now = mono + offset
        bench.feed(to_ros(build(Op(who=1, seq=i), bench.keys, now, [])), now, mono)     # verifier 看得到每次跳動
        for signed_at, m in held:
            bench.node._replay_window = bench._window(1)            # 排除重放檢查，只看時間規則
            event, _ = bench.feed(to_ros(m), now, mono)
            assert not event.ok or mono - signed_at <= ttl * 10**6 + SKEW_NS + lead
        held.append((mono, build(Op(ttl=ttl, age=-lead), bench.keys, now, [])))


@n(400)
@given(ahead=st.one_of(st.integers(SKEW_NS + 1, 10**9), st.integers(SKEW_NS + 1, 10**13)), ttl=u32, late=st.integers(-SKEW_NS, 10**9))
def test_refused_future_command_stays_refused(bench, ahead, ttl, late):
    """V11 因領先而被拒的命令，等它的時間到了再送仍不接受；同身分序號更大的新命令不受影響（P1-03）。"""
    bench.reset()
    m = build(Op(seq=5, ttl=ttl, age=-ahead), bench.keys, T0, [])
    assert bench.feed(to_ros(m), T0)[0].result_code == spec.EXPIRED
    now = T0 + ahead + late
    assert not bench.feed(to_ros(m), now)[0].ok
    assert bench.feed(to_ros(build(Op(seq=6), bench.keys, now, [])), now)[0].ok


@n(400)
@given(lead=st.integers(0, SKEW_NS), gap=st.integers(0, SKEW_NS), back=st.integers(SKEW_NS + 1, 10**11), age=st.integers(-SKEW_NS, 10**9))
def test_command_held_across_clock_step_stays_refused(bench, lead, gap, back, age):
    """V12 倒退前簽的命令，在倒退後任何時間送達都不接受，即使 signer 領先到容許上限（P1-03）。"""
    bench.reset()
    bench.node._clock_offset_ns = T0
    held = build(Op(ttl=U32, age=-lead), bench.keys, T0, [])
    other = to_ros(build(Op(who=1), bench.keys, T0, []))
    bench.feed(other, T0, 0)
    bench.feed(other, T0 + gap - back, gap)                      # 倒退在簽章後 gap 內被察覺
    now = T0 + lead + age                                        # 倒退後的時鐘又走到簽章時間附近
    assume(now >= T0 + gap - back)
    assert not bench.feed(to_ros(held), now, now - T0 + back)[0].ok


@n(1500)
@given(size=st.sampled_from([1, 2, 3, 5, 64, 1000]), base=st.sampled_from([0, 2**32 - 40, 2**63, U64 - 2100]),
       steps=st.lists(st.tuples(st.integers(0, 2), st.one_of(st.integers(0, 12), st.integers(0, 2100))), max_size=60))
def test_replay_window_matches_reference(size, base, steps):
    """V5 ReplayWindow 單獨比對；三組身分互不影響。"""
    window, model = ReplayWindow(size), {}
    for who, d in steps:
        ident = [('a', 'k'), ('b', 'k'), ('a', 'j')][who]
        assert window.check_and_update(*ident, base + d) == model.setdefault(ident, spec.RefWindow(size)).accept(base + d)


@n(200)
@given(k=st.integers(1, 3))
def test_source_stamp_field_change_is_rejected(bench, k):
    """V6 改寫 source_stamp 欄位（sec-k, nanosec+k*10^9）會被拒絕（P1-32）。V2 只改單一子欄位，不涵蓋這種寫法。"""
    bench.reset()
    m = build(Op(), bench.keys, T0, [])
    event, _ = bench.feed(to_ros(replace(m, sec=m.sec - k, nsec=m.nsec + k * 10**9)), T0)
    assert event.result_code == spec.SCHEMA_ERROR


@n(400)
@given(ttl=u32, age=st.integers(0, 1200 * 10**6), stall=st.integers(0, 1200 * 10**6))
def test_time_spent_verifying_counts(bench, ttl, age, stall):
    """V13 驗章期間經過的時間也計入 age：發佈當下已過期就不發佈（P1-26）。"""
    bench.reset()
    m, verify = build(Op(ttl=ttl, age=age), bench.keys, T0, []), bench.node._backend.verify

    def slow(*args):
        bench.clock.ns += stall
        bench.mono_ns += stall
        return verify(*args)
    bench.node._backend.verify = slow
    try:
        event, verified = bench.feed(to_ros(m), T0)
    finally:
        bench.node._backend.verify = verify
    assert event.ok == bool(verified) == (age + stall <= min(ttl, spec.MAX_TTL) * 10**6)


@n(400)
@given(ttl=u32, over=st.integers(1, 10**12), seq=st.integers(1, U64), lower=st.integers(1, U64))
def test_expired_command_does_not_use_its_sequence(bench, ttl, over, seq, lower):
    """V15 過期的合法簽章不會用掉序號：之後序號較小的新命令仍被接受。"""
    bench.reset()
    late = build(Op(seq=seq, ttl=ttl, age=min(ttl, spec.MAX_TTL) * 10**6 + over), bench.keys, T0, [])
    assert bench.feed(to_ros(late), T0)[0].result_code == spec.EXPIRED
    assert bench.feed(to_ros(build(Op(seq=seq - min(seq, lower)), bench.keys, T0, [])), T0)[0].ok


def test_robot_id_selects_both_outputs(bench, monkeypatch):
    """V17 設定 robot_id 後，命令與事件都輸出到這台機器人自己的 topic。"""
    init = Node.__init__
    monkeypatch.setattr(Node, '__init__', lambda self, name: init(
        self, name, cli_args=['--ros-args', '-p', 'robot_id:=robot1']))
    node = type(bench.node)()
    names = [p.topic_name for p in node.publishers]
    node.destroy_node()
    assert '/robot1/cmd_vel/verified' in names and '/robot1/pqc/verify_event' in names, names


def test_unexpected_error_is_reported_and_blocks_the_command(bench):
    """V16 驗證過程發生未預期的例外時，回報 INTERNAL_ERROR、不發佈，之後仍能處理命令。"""
    bench.reset()
    m, verify = to_ros(build(Op(), bench.keys, T0, [])), bench.node._backend.verify

    def broken(*args):
        raise RuntimeError('injected')
    bench.node._backend.verify = broken
    try:
        event, verified = bench.feed(m, T0)
    except RuntimeError as exc:
        raise AssertionError('例外傳出 callback，節點會結束') from exc
    finally:
        bench.node._backend.verify = verify
    assert event.result_code == spec.INTERNAL and not event.ok and not verified
    assert bench.feed(m, T0)[0].ok


@n(400)
@given(source=text, key=text, extra=st.sampled_from([0, 0, 250, 300]))
def test_event_names_are_bounded_and_printable(bench, source, key, extra):
    """V14 未受信任的名稱在事件中有長度上限，且沒有控制字元（P1-35）。"""
    bench.reset()
    m = replace(build(Op(), bench.keys, T0, []), source='x' * extra + source, key=key, schema=spec.SCHEMA)
    event, _ = bench.feed(to_ros(m), T0)
    assert (event.source_id, event.key_id) == (spec.shown(m.source), spec.shown(m.key))
    assert len(event.source_id) <= 256 and len(event.reason) <= 1024
    assert (event.source_id + event.key_id + event.reason).isprintable()


# ---- 以下性質依文件應成立，目前已知不成立。strict=True：一旦修好，測試會以 XPASS 失敗提醒更新。

@pytest.mark.xfail(strict=True, raises=AssertionError, reason='P1-03')
@n(200)
@given(ahead=st.integers(1, 10**15))
def test_age_ns_reports_the_documented_difference_strict(bench, ahead):
    """V7 benchmark_plan：age_ns 是接收時間與 source stamp 的差距。未來時間戳不應回報成 0。"""
    bench.reset()
    event, _ = bench.feed(to_ros(build(Op(age=-ahead), bench.keys, T0, [])), T0)
    assert event.age_ns != 0 or not event.ok
