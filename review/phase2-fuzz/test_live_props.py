"""真實節點層：以 DDS 驅動 verifier_node，與同一個參考模型比對。每個 shard 需有自己的 ROS_DOMAIN_ID。"""
import time
import pytest
import rclpy
from hypothesis import given, strategies as st

import cdr, spec, wire
from live import EPOCHS, MAX_BATCH, Live
from ops import build, new_stats
from spec import replace
from strategies import n, ops

STATS = new_stats()


@pytest.fixture(scope='module')
def live():
    rclpy.init()
    node = Live()
    yield node
    print('\nresult code 分布:', dict(STATS), 'verifier RSS:', node.rss_mib(), 'MiB')
    node.stop()


def compare(live, msgs, model):
    events, verified = live.batch([cdr.encode(vars(m)) for m in msgs])
    assert len(events) == len(msgs)
    now, want = time.time_ns(), []
    for m, e in zip(msgs, events):
        m = replace(m, **{k: getattr(m, k).split('\0')[0] for k in ('source', 'key', 'schema', 'frame')})  # P1-32：wire 會截斷
        allowed = model.step(m, now)
        assert e.result_code in allowed, f'model={[spec.NAMES[c] for c in allowed]} got={spec.NAMES[e.result_code]} {m}'
        assert e.ok == (e.result_code == spec.OK) and (e.source_id, e.key_id, e.sequence) == (spec.shown(m.source), spec.shown(m.key), m.seq)
        STATS[spec.NAMES[e.result_code]] += 1
        if e.ok:
            want.append(m.cmd)
    assert verified == want


@n(250)
@given(seq=ops(max_size=2 * MAX_BATCH, live=True))
def test_live_sequences_match_reference_model(live, seq):
    """L1 只有合法、未過期、未重放的訊息會出現在 /cmd_vel/verified，內容逐位元相同，順序一致。
    時鐘是真實時間，因此 age 只取離 TTL 邊界 3 秒以上的值；精確邊界由 V4 檢查。"""
    epoch = live.next_epoch()
    model = spec.RefVerifier(live.keys.trust, live.keys.signed, ready=live.ready, max_ttl=live.max_ttl)
    now, history = time.time_ns(), []
    msgs = [build(op, live.keys, now, history, live.keys.identities(epoch)) for op in seq]
    for i in range(0, len(msgs), MAX_BATCH):
        compare(live, msgs[i:i + MAX_BATCH], model)


def test_commands_from_before_startup_are_refused(live):
    """L4 就緒前簽的合法命令以 EXPIRED 拒絕，即使 TTL 還沒到（P1-07）。同身分在就緒後簽的命令不受影響。"""
    epoch = live.next_epoch()
    old = wire.base(live.keys, live.ready[0] - 1, seq=1, epoch=epoch)       # ttl 為 U32
    new = wire.base(live.keys, time.time_ns(), seq=2, epoch=epoch)
    events, verified = live.batch([cdr.encode(vars(m)) for m in (old, new)])
    assert [e.result_code for e in events] == [spec.EXPIRED, spec.OK] and verified == [new.cmd]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason='P1-34')
def test_every_received_message_produces_an_event_strict(live):
    """L2 message_spec：「verifier 每次收到 SignedTwist 都必須發出一筆 VerificationEvent」。無法解碼的封包沒有事件。"""
    events, _ = live.batch([wire.apply(wire.TEMPLATE[:200], wire.base(live.keys, time.time_ns()))])
    assert len(events) == 1


@pytest.mark.xfail(strict=True, raises=AssertionError, reason='P1-32')
@pytest.mark.parametrize('name', ['schema', 'source', 'key'])
def test_wire_string_suffix_is_rejected_strict(live, name):
    """L3 字串欄位在 wire 上被附加 NUL 與任意 bytes，應視為受保護欄位遭竄改而拒絕。"""
    m = wire.base(live.keys, time.time_ns(), epoch=live.next_epoch())
    events, _ = live.batch([cdr.encode({**vars(m), name: getattr(m, name).encode() + b'\0evil'})])
    assert not events[0].ok
