"""T1 離線：編碼與規格一致、可唯一解碼、邊界值。直接匯入產品的 TwistAdapter。"""
import math, random, struct, sys
from common import *
from ros2_pqc_crypto.adapters import TwistAdapter
SEED = int(sys.argv[1]) if len(sys.argv) > 1 else 20261223
N = 50000
R = random.Random(SEED)
print(f'seed={SEED} n={N}')


def product(cmd, version, schema, topic, source, key, stamp_ns, seq, ttl):
    m = Twist()
    m.linear.x, m.linear.y, m.linear.z, m.angular.x, m.angular.y, m.angular.z = cmd
    return TwistAdapter(payload_schema=schema, payload_version=version).build_canonical_bytes(
        m, topic_name=topic, source_id=source, key_id=key, source_stamp_ns=stamp_ns, sequence=seq, ttl_ms=ttl)


def decode(b):
    """從 canonical bytes 反向還原；能還原且無剩餘位元組，即表示編碼可唯一解碼。"""
    i = 1; out = [b[0]]
    for _ in range(4):
        n = int.from_bytes(b[i:i + 4], 'little'); i += 4
        out.append(b[i:i + n].decode()); assert len(b[i - 0:i + n]) == n; i += n
    out += struct.unpack_from('<QQI', b, i); i += 20
    out.append(b[i:i + 48]); assert i + 48 == len(b)
    return tuple(out)


ALPH = ['a', '/', '\0', '\x01', 'é', 'e\u0301', '\ufffd', '中', '😀', '.', '1']
SP = [0.0, -0.0, math.inf, -math.inf, math.nan, 5e-324, -5e-324, 1.7976931348623157e308, 1.0]
rs = lambda: ''.join(R.choice(ALPH) for _ in range(R.choice([0, 1, 2, 3, 8, 40])))
rf = lambda: R.choice(SP) if R.random() < .4 else struct.unpack('<d', R.randbytes(8))[0]
ri = lambda bits: R.choice([0, 1, 2**bits - 1, R.getrandbits(bits)])
seen = {}; collisions = spec_diff = dec_fail = 0
for _ in range(N):
    a = ([rf() for _ in range(6)], ri(8), rs(), rs(), rs(), rs(), ri(64), ri(64), ri(32))
    b = product(*a)
    ident = (a[1], a[2], a[3], a[4], a[5], a[6], a[7], a[8], b''.join(struct.pack('<d', v) for v in a[0]))
    spec = spec_encode(a[0], version=a[1], schema=a[2], topic=a[3], source=a[4], key=a[5], stamp_ns=a[6], seq=a[7], ttl=a[8])
    spec_diff += spec != b
    dec_fail += decode(b) != ident
    collisions += seen.setdefault(b, ident) != ident
print(f'spec_mismatch={spec_diff} decode_mismatch={dec_fail} collisions={collisions} distinct={len(seen)}')

base = dict(cmd=[0.0] * 6, version=1, schema=SCHEMA, topic=TOPIC, source='ab', key='c', stamp_ns=1, seq=1, ttl=1)
enc = lambda **k: product(**{**base, **k})
print('字串邊界 (ab,c) vs (a,bc) 不同:', enc() != enc(source='a', key='bc'))
print('0.0 與 -0.0 不同:', enc() != enc(cmd=[-0.0] + [0.0] * 5))
nan1, nan2 = (struct.unpack('<d', struct.pack('<Q', x))[0] for x in (0x7ff8000000000000, 0x7ff8000000000001))
print('不同 NaN payload 的編碼不同:', enc(cmd=[nan1] + [0.0] * 5) != enc(cmd=[nan2] + [0.0] * 5))
print('NFC 與 NFD 不同:', enc(source='é') != enc(source='e\u0301'))
for name, kw in [('stamp_ns=-1', dict(stamp_ns=-1)), ('ttl=-1', dict(ttl=-1)), ('ttl=2**32', dict(ttl=2**32)),
                 ('version=256', dict(version=256)), ('lone surrogate', dict(source='\ud800'))]:
    try:
        enc(**kw); print(name, 'accepted')
    except Exception as e:
        print(f'{name}: {type(e).__name__}: {e}')
