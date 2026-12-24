import os
from hypothesis import settings, strategies as st
from ops import MUTATIONS, Op
from spec import SKEW_NS, U32, U64, is_finite

SCALE = float(os.environ.get('EXAMPLES', '1'))


def n(count):
    return settings(max_examples=max(5, int(count * SCALE)))


# double 以 64-bit 位元樣式產生，含 ±0、次正規、±Inf、quiet / signaling NaN 與任意 payload
SPECIAL = [0, 1 << 63, 1, 0x000FFFFFFFFFFFFF, 0x0010000000000000, 0x7FEFFFFFFFFFFFFF, 0x7FF0000000000000,
           0xFFF0000000000000, 0x7FF8000000000000, 0xFFF8000000000000, 0x7FF0000000000001, 0x7FF8DEADBEEF0001,
           0x3FF0000000000000, 0xBFF0000000000000]
f64 = st.one_of(st.sampled_from(SPECIAL), st.integers(0, U64))
u8 = st.integers(0, 255)
u32 = st.one_of(st.sampled_from([0, 1, U32 - 1, U32]), st.integers(0, U32))
u64 = st.one_of(st.sampled_from([0, 1, U32, U32 + 1, 2**63 - 1, 2**63, U64 - 1, U64]), st.integers(0, U64))
# 排除 surrogate：它們無法以 UTF-8 編碼，另有測試要求必須拒絕
text = st.one_of(st.sampled_from(['', '\0', 'a', 'a\0', 'é', 'e\u0301', '\ufffd', '\U0001f916', '/cmd_vel/raw']),
                 st.text(st.characters(codec='utf-8'), max_size=40))
cmd = st.tuples(*[f64] * 6)
finite_cmd = st.tuples(*[f64.map(lambda b: b if is_finite(b) else b ^ 1 << 62)] * 6)
payload = st.fixed_dictionaries(dict(version=u8, schema=text, topic=text, source=text, key=text, stamp_ns=u64,
                                     seq=u64, ttl=u32, cmd=cmd))


@st.composite
def ops(draw, max_size=12, live=False):
    """一段訊息：序號集中在同一基準附近，才會碰到視窗邊界、重複與亂序。"""
    base = draw(st.sampled_from([0, 1000, 2**63 - 5, U64 - 140]))
    ms = 10**6
    one = st.builds(
        Op, who=st.integers(0, 4) if draw(st.booleans()) else st.just(0),
        seq=st.one_of(st.integers(0, 6), st.integers(0, 140)).map(lambda d: base + d),
        cmd=st.one_of(finite_cmd, finite_cmd, finite_cmd, cmd),
        ttl=st.just(60_000) if live else st.one_of(st.sampled_from([0, 1, 500, U32]), st.integers(0, 2000)),
        age=st.sampled_from([0, 2000 * ms, -5000 * ms, 63_000 * ms]) if live else
        st.one_of(st.just(0), st.sampled_from([500 * ms - 1, 500 * ms, 500 * ms + 1, ms, ms + 1, 1, -1, -SKEW_NS, -SKEW_NS - 1]),
                  st.integers(-SKEW_NS, 0),
                  st.integers(-3000 * ms, 3000 * ms)),
        advance=st.just(0) if live else st.one_of(st.just(0), st.integers(0, 600 * ms)),
        mutation=st.one_of(st.just('none'), st.sampled_from(MUTATIONS)), arg=st.integers(0, 2**67),
        resend=st.one_of(st.just(-1), st.just(-1), st.integers(0, max_size)))
    return draw(st.lists(one, min_size=1, max_size=max_size))
