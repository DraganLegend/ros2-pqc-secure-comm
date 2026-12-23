"""T2 真實 verifier_node：欄位涵蓋、等價 wire 表示、NaN、畸形簽章、超長輸入。攻擊者只改 bytes，不持有私鑰。"""
import itertools, math, struct
from rclpy.serialization import deserialize_message, serialize_message
from common import *
rclpy.init()
extra = '/tmp/trust_fffd.yaml'
open(extra, 'w').write(open(TRUST).read().replace('demo_source_mldsa44_pub.key', f'{KEYS}/trust/demo_source_mldsa44_pub.key')
                       + f'- source_id: "bot\\uFFFD"\n  key_id: {KEY}\n  sig_scheme: ML_DSA_44\n'
                         f'  public_key_path: {KEYS}/trust/demo_source_mldsa44_pub.key\n  enabled: true\n')
rig = Rig(trust=extra, log='/tmp/t2_verifier.log')
seq = itertools.count(1)


def case(label, mutate=None, **kw):
    f = signed_fields(seq=next(seq), **kw)
    if mutate:
        f.update(mutate(f))
    ev, tw = rig.send(cdr(f), timeout=5)
    print(f'{label}: {show(ev, tw)}')
    return ev, tw, f


# 手寫 CDR 與 rclpy 一致性
f = signed_fields(seq=0); m = SignedTwist()
m.header.stamp.sec, m.header.stamp.nanosec = f['hsec'], f['hnsec']
(m.command.linear.x, m.command.linear.y, m.command.linear.z, m.command.angular.x, m.command.angular.y, m.command.angular.z) = f['cmd']
m.payload_version, m.payload_schema = 1, SCHEMA
m.source_stamp.sec, m.source_stamp.nanosec = f['sec'], f['nsec']
m.sequence, m.ttl_ms, m.source_id, m.key_id, m.sig_scheme, m.hash_scheme = 0, TTL, SRC, KEY, 1, 1
m.payload_digest, m.signature = list(f['digest']), list(f['signature'])
# 對齊用的填充位元組 rclpy 未清零，因此把兩者都還原後再以手寫編碼器比較
def norm(raw):
    d = deserialize_message(raw, SignedTwist)
    c, a = d.command, lambda s: s.encode()
    return cdr(dict(hsec=d.header.stamp.sec, hnsec=d.header.stamp.nanosec, frame=a(d.header.frame_id),
                    cmd=(c.linear.x, c.linear.y, c.linear.z, c.angular.x, c.angular.y, c.angular.z), version=d.payload_version,
                    schema=a(d.payload_schema), sec=d.source_stamp.sec, nsec=d.source_stamp.nanosec, seq=d.sequence, ttl=d.ttl_ms,
                    source=a(d.source_id), key=a(d.key_id), sig_scheme=d.sig_scheme, hash_scheme=d.hash_scheme,
                    digest=bytes(d.payload_digest), signature=bytes(d.signature)))


print('手寫 CDR 與 rclpy 一致（忽略填充）:', norm(serialize_message(m)) == cdr(f) == norm(cdr(f)), len(serialize_message(m)) == len(cdr(f)))

print('\n--- A 欄位涵蓋（每次只改一個欄位）')
case('控制組：不改')
case('header.stamp 改為 0', lambda f: dict(hsec=0, hnsec=0))
case('header.frame_id 改為 forged_frame', lambda f: dict(frame=b'forged_frame'))
for i, n in enumerate(['linear.x', 'linear.y', 'linear.z', 'angular.x', 'angular.y', 'angular.z']):
    case(f'command.{n} 改變', lambda f, i=i: dict(cmd=tuple(v + (j == i) for j, v in enumerate(f['cmd']))))
case('command.linear.y 0.0 改 -0.0', lambda f: dict(cmd=(f['cmd'][0], -0.0) + f['cmd'][2:]))
case('payload_version=2', lambda f: dict(version=2))
case('payload_schema 改變', lambda f: dict(schema=b'ros2_pqc.twist.v2'))
case('source_stamp +1ns', lambda f: dict(nsec=f['nsec'] + 1))
case('sequence +1000', lambda f: dict(seq=f['seq'] + 1000))
case('ttl_ms -1', lambda f: dict(ttl=f['ttl'] - 1))
case('source_id 改變', lambda f: dict(source=b'other'))
case('key_id 改變', lambda f: dict(key=b'other'))
bad = {s: 0 for s in ('sig_scheme', 'hash_scheme')}
for s in bad:
    for v in [0] + list(range(2, 256)):
        f = signed_fields(seq=10**6)
        f[s] = v
        ev, tw = rig.send(cdr(f), settle=0)
        bad[s] += not (ev and CODES[ev.result_code] == 'ALG_UNSUPPORTED' and tw is None)
print('sig_scheme / hash_scheme 其餘 255 個值未被拒絕的數量:', bad)
case('payload_digest 改 1 bit', lambda f: dict(digest=bytes([f['digest'][0] ^ 1]) + f['digest'][1:]))
case('payload_digest 空', lambda f: dict(digest=b''))
case('payload_digest 尾端多 1 byte', lambda f: dict(digest=f['digest'] + b'\0'))

print('\n--- B 相同簽章、不同 wire 表示')
for k in (1, 2, 3):
    ev, tw, f = case(f'source_stamp (sec-{k}, nanosec+{k}e9)', lambda f, k=k: dict(sec=f['sec'] - k, nsec=f['nsec'] + k * 10**9))
    print('   wire nanosec =', f['nsec'])
for fld, base in (('schema', SCHEMA), ('source', SRC), ('key', KEY)):
    ev, tw, f = case(f'{fld} 附加 NUL+evil', lambda f, fld=fld: {fld: f[fld] + b'\0evil'})
    print(f'   wire={f[fld]!r} event.source_id={ev.source_id!r} event.key_id={ev.key_id!r}')
case('source_id wire=bot\\xff，簽章對象為 bot+U+FFFD', lambda f: dict(source=b'bot\xff'), source='bot\ufffd')

print('\n--- C 數值極端（已合法簽章）')
for v in (math.nan, math.inf, -math.inf, -0.0, 5e-324, 1.7976931348623157e308):
    ev, tw, _ = case(f'linear.x={v!r}', cmd6=(v, 0, 0, 0, 0, 0))
    print('   /cmd_vel/verified linear.x =', tw and tw.linear.x)
snan = struct.unpack('<d', struct.pack('<Q', 0x7ff0000000000001))[0]
case('linear.x=sNaN(0x7ff0000000000001)', cmd6=(snan, 0, 0, 0, 0, 0))

print('\n--- D 畸形但可反序列化')
case('source_stamp=(-1,0)', lambda f: dict(sec=-1, nsec=0))
case('source_stamp=(-2^31,0)', lambda f: dict(sec=-2**31, nsec=0))
case('source_stamp=(2^31-1,2^32-1)', lambda f: dict(sec=2**31 - 1, nsec=2**32 - 1))
case('所有字串為空', lambda f: dict(schema=b'', source=b'', key=b''))
for n, g in [('空', lambda s: b''), ('1 byte', lambda s: s[:1]), ('少 1 byte', lambda s: s[:-1]), ('多 1 byte', lambda s: s + b'\0'),
             ('全 0', lambda s: bytes(len(s))), ('全 ff', lambda s: b'\xff' * len(s)), ('1 MiB', lambda s: s + bytes(2**20))]:
    case(f'signature {n}', lambda f, g=g: dict(signature=g(f['signature'])))
case('payload_schema 為 4 MiB', lambda f: dict(schema=b'A' * 2**22))
case('source_id 為 4 MiB', lambda f: dict(source=b'A' * 2**22))
case('payload_schema 含換行與 ANSI', lambda f: dict(schema=b'x\n[INFO] fake \x1b[31m'))
case('控制組：結束時仍可驗證')
print('verifier alive:', rig.alive())
rig.stop()
