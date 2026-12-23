"""測試架自身的檢查：獨立 CDR 編碼器與 rclpy 的解碼一致；樣板填入真值後就是合法訊息；規格編碼器的固定向量。"""
import random
from hypothesis import given, strategies as st
from rclpy.serialization import deserialize_message
from ros2_pqc_interfaces.msg import SignedTwist

import cdr, spec, wire
from harness import Keys, from_ros
from spec import Msg, replace
from strategies import cmd, n, u8, u32, u64

wire_text = st.text(st.characters(codec='utf-8', exclude_characters='\0'), max_size=30)


@n(500)
@given(m=st.builds(Msg, cmd=cmd, sec=st.integers(-2**31, 2**31 - 1), nsec=u32, seq=u64, ttl=u32, source=wire_text,
                   key=wire_text, version=u8, schema=wire_text, sig_scheme=u8, hash_scheme=u8, digest=st.binary(max_size=40),
                   signature=st.binary(max_size=40), hsec=st.integers(-2**31, 2**31 - 1), hnsec=u32, frame=wire_text),
       end=st.sampled_from('<>'))
def test_cdr_codec_agrees_with_rclpy(m, end):
    raw = cdr.encode(vars(m), end)
    assert from_ros(deserialize_message(raw, SignedTwist)) == m
    assert not any(cdr.alias_kinds(cdr.parse(raw), vars(m)))


def test_template_becomes_the_signed_message():
    keys = Keys(epochs=3)
    for stamp in (wire.T_STAMP + 5, 1_766_000_000_123_456_789):
        original = wire.base(keys, stamp, seq=77, epoch=2)
        assert wire.apply(wire.TEMPLATE, original) == cdr.encode(vars(original))
        assert keys.signed(0, spec.msg_digest(original), original.signature)


def test_mutations_differ_and_are_seeded():
    a = [wire.mutate(random.Random(i))[1] for i in range(500)]
    assert a == [wire.mutate(random.Random(i))[1] for i in range(500)]
    assert sum(x == wire.TEMPLATE for x in a) < 25


def test_spec_encoder_fixed_vector():
    """手算向量，避免規格編碼器與產品犯相同錯誤。"""
    got = spec.encode(version=1, schema='s', topic='', source='é', key='k', stamp_ns=258, seq=3, ttl=4,
                      cmd=(0x3FF0000000000000, 1 << 63, 0, 0, 0, 0x7FF0000000000000))
    assert got.hex() == ('01' '0100000073' '00000000' '02000000c3a9' '010000006b' '0201000000000000' '0300000000000000'
                         '04000000' '000000000000f03f' '0000000000000080' + '00' * 24 + '000000000000f07f')
