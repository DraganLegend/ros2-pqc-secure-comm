"""TwistAdapter.build_canonical_bytes 的性質。期望值來自 spec.py（獨立撰寫）。"""
import pytest
from geometry_msgs.msg import Twist
from hypothesis import assume, given, strategies as st

import spec
from harness import fill_twist
from ros2_pqc_crypto.adapters import TwistAdapter
from strategies import cmd, f64, n, payload, text, u32, u64

FIELDS = ('version', 'schema', 'topic', 'source', 'key', 'stamp_ns', 'seq', 'ttl')


def product(p):
    return TwistAdapter(payload_schema=p['schema'], payload_version=p['version']).build_canonical_bytes(
        fill_twist(Twist(), p['cmd']), topic_name=p['topic'], source_id=p['source'], key_id=p['key'],
        source_stamp_ns=p['stamp_ns'], sequence=p['seq'], ttl_ms=p['ttl'])


@n(4000)
@given(payload)
def test_matches_independent_spec_encoder(p):
    """C1 符合規格：逐 byte 等於只依文件寫成的編碼器。"""
    assert product(p) == spec.encode(**p)


@n(2000)
@given(payload)
def test_deterministic(p):
    """C2 決定性：不同 adapter 與 Twist 實例得到相同 bytes。"""
    assert product(p) == product(p)


@n(4000)
@given(payload)
def test_reversible(p):
    """C3 可逆：獨立解碼器能剛好用完所有 bytes 並還原全部欄位（含 NaN payload 與 -0.0），所以編碼是單射。"""
    assert spec.decode(product(p)) == p


@n(4000)
@given(payload, st.data())
def test_every_field_is_bound(p, data):
    """C4 欄位綁定：只改任何一個欄位（六個分量各自算一個），bytes 必定改變。"""
    name = data.draw(st.sampled_from(FIELDS + tuple(range(6))))
    q = dict(p)
    if isinstance(name, int):
        v = data.draw(f64)
        q['cmd'] = p['cmd'][:name] + (v,) + p['cmd'][name + 1:]
    else:
        q[name] = data.draw({'version': st.integers(0, 255), 'ttl': u32, 'stamp_ns': u64, 'seq': u64}.get(name, text))
    assume(q != p)
    assert product(q) != product(p)


@n(2000)
@given(payload, st.data())
def test_string_boundaries_are_unambiguous(p, data):
    """C5 相鄰字串之間搬移字元（串接後相同），bytes 必須不同。"""
    a, b = data.draw(st.sampled_from([('schema', 'topic'), ('topic', 'source'), ('source', 'key')]))
    joined = p[a] + p[b]
    assume(joined)
    cut = data.draw(st.integers(0, len(joined)))
    q = {**p, a: joined[:cut], b: joined[cut:]}
    assume(q != p)
    assert product(q) != product(p)


@n(1000)
@given(payload, st.sampled_from([('version', 8), ('stamp_ns', 64), ('seq', 64), ('ttl', 32)]),
       st.integers(1, 2**70), st.booleans())
def test_out_of_range_integers_are_refused(p, field, d, negative):
    """C6 超出固定寬度的整數必須拋例外，不能截斷或回繞成另一個合法值。"""
    name, width = field
    with pytest.raises(Exception):
        product({**p, name: -d if negative else 2**width - 1 + d})


@n(1000)
@given(payload, st.sampled_from(['schema', 'topic', 'source', 'key']), st.integers(0xD800, 0xDFFF), text)
def test_unencodable_text_is_refused(p, name, cp, tail):
    """C7 無法以 UTF-8 表示的字串必須拋例外，不能替換後繼續。"""
    with pytest.raises(UnicodeEncodeError):
        product({**p, name: chr(cp) + tail})


@pytest.mark.parametrize('name', ['schema', 'topic', 'source', 'key'])
def test_long_strings(name):
    """C8 長字串邊界：長度跨過 1、2 bytes 可表示的範圍，以及 4 MiB。"""
    base = dict(version=1, schema='s', topic='t', source='a', key='k', stamp_ns=0, seq=0, ttl=0, cmd=(0,) * 6)
    for size in (255, 256, 65535, 65536, 2**22):
        p = {**base, name: 'x' * size}
        assert product(p) == spec.encode(**p) and spec.decode(product(p)) == p
