#!/usr/bin/env python3
"""在同一行程內直接呼叫產品的 SignerNode / VerifierNode callback，用固定時鐘檢查邊界。
只替換時鐘與 publisher（記錄輸出），簽章、驗章、TTL、replay 都是產品程式碼。"""
import copy
import hashlib
import sys
import time
from types import SimpleNamespace

import rclpy
from geometry_msgs.msg import Twist
from rclpy.clock import ClockType
from rclpy.time import Time
from ros2_pqc_signer.signer_node import SignerNode
from ros2_pqc_verifier.verifier_node import VerifierNode

KEYS = sys.argv[1]
NAMES = {0: 'OK', 1: 'SCHEMA', 2: 'ALG', 3: 'DIGEST_MISMATCH', 4: 'SIG_INVALID', 5: 'REPLAY',
         6: 'EXPIRED', 7: 'KEY', 8: 'INTERNAL_ERROR'}
MS = 1_000_000
S = 1_000_000_000
T0 = 1_800_000_000 * S + 123_456_789
FAIL = 0


class Clock:
    ns = T0

    def now(self):
        return Time(nanoseconds=self.ns, clock_type=ClockType.ROS_TIME)


class Rec:
    def __init__(self):
        self.msgs = []

    def publish(self, m):
        self.msgs.append(copy.deepcopy(m))


rclpy.init(args=['--ros-args', '-p', f'trust_store_path:={KEYS}/trust/trust_store.yaml',
                 '-p', f'private_key_path:={KEYS}/signer/mldsa44_private.key'])
signer, sclk = SignerNode(), Clock()
signer.get_clock = lambda: sclk
signer._publisher = Rec()


def sign(stamp=T0, ttl=500, x=1.0):
    n = len(signer._publisher.msgs)
    sclk.ns, signer._ttl_ms = stamp, ttl
    t = Twist()
    t.linear.x = x
    signer._on_raw_twist(t)
    out = signer._publisher.msgs[n:]
    return out[0] if out else None


def new_verifier():
    v = VerifierNode()
    v.clk = Clock()
    v.get_clock = lambda: v.clk
    v._event_publisher, v._verified_publisher = Rec(), Rec()
    return v


def verify(m, now, v=None):
    v = v or new_verifier()
    v.clk.ns = now
    n = len(v._verified_publisher.msgs)
    v._on_signed_twist(m)
    e = v._event_publisher.msgs[-1]
    return SimpleNamespace(result_code=e.result_code, age_ns=e.age_ns, reason=e.reason,
                           forwarded=len(v._verified_publisher.msgs) - n)


def show(cid, what, e, expect):
    global FAIL
    got = NAMES[e.result_code]
    good = got == expect and e.forwarded == (1 if expect == 'OK' else 0)
    FAIL |= not good
    print(f'{cid:4} {"as-expected" if good else "UNEXPECTED "} {what}: {got} age_ns={e.age_ns} forwarded={e.forwarded}'
          + (f' | {e.reason}' if got == 'INTERNAL_ERROR' else ''))


m = sign()
show('B1', 'age == ttl (500 ms)', verify(m, T0 + 500 * MS), 'OK')
show('B2', 'age == ttl + 1 ns', verify(m, T0 + 500 * MS + 1), 'EXPIRED')
show('B3', 'ttl=0, age=0', verify(sign(ttl=0), T0), 'OK')
show('B4', 'ttl=0, age=1 ns', verify(sign(ttl=0), T0 + 1), 'EXPIRED')
big = sign(ttl=2**32 - 1)
show('B5', 'ttl=2^32-1, age=49 days', verify(big, T0 + 49 * 86400 * S), 'OK')
show('B6', 'ttl=2^32-1, age=50 days', verify(big, T0 + 50 * 86400 * S), 'EXPIRED')

for d, label in ((1, '1 ns'), (60 * S, '60 s'), (365 * 86400 * S, '365 days')):
    show('B7', f'stamp {label} in the future', verify(sign(T0 + d), T0), 'OK')

print('-- 簽章涵蓋範圍')


def redigest(m):
    v = new_verifier()
    ns = m.source_stamp.sec * S + m.source_stamp.nanosec
    m.payload_digest = list(hashlib.sha256(v._adapter.build_canonical_bytes(
        m.command, topic_name='/cmd_vel/raw', source_id=m.source_id, key_id=m.key_id,
        source_stamp_ns=ns, sequence=m.sequence, ttl_ms=m.ttl_ms)).digest())
    return m


for cid, field in (('B8', 'source_stamp'), ('B9', 'ttl_ms')):
    t = copy.deepcopy(m)
    if field == 'ttl_ms':
        t.ttl_ms = 60_000
    else:
        t.source_stamp.sec += 5
    show(cid, f'{field} modified', verify(t, T0 + 5 * S), 'DIGEST_MISMATCH')
    show(cid, f'{field} modified + digest recomputed', verify(redigest(t), T0 + 5 * S), 'SIG_INVALID')
t = copy.deepcopy(m)
t.header.stamp.sec += 100_000
show('B10', 'header.stamp modified (not signed, not used by verifier)', verify(t, T0), 'OK')
show('B10', 'header.stamp modified, message really expired', verify(t, T0 + 5 * S), 'EXPIRED')
t = copy.deepcopy(m)
t.source_stamp.sec -= 1
t.source_stamp.nanosec += S
show('B11', 'non-normalised nanosec, same total ns', verify(t, T0), 'OK')
t = copy.deepcopy(m)
t.source_stamp.sec = -2**31
show('B12', 'forged source_stamp.sec = -2^31', verify(t, T0), 'INTERNAL_ERROR')

print('-- 與 replay 檢查的互動')
v = new_verifier()
a, b = sign(x=1.0), sign(x=0.0)
show('B13', 'first delivery', verify(a, T0, v), 'OK')
show('B13', 'duplicate inside ttl', verify(a, T0 + 100 * MS, v), 'REPLAY')
show('B13', 'duplicate after ttl', verify(a, T0 + 600 * MS, v), 'EXPIRED')
v = new_verifier()
old, new = sign(x=1.0), sign(T0 + 50 * MS, x=0.0)
show('B14', 'newer STOP first', verify(new, T0 + 60 * MS, v), 'OK')
show('B14', 'older GO afterwards, inside ttl', verify(old, T0 + 450 * MS, v), 'OK')
print('     forwarded linear.x order:', [c.linear.x for c in v._verified_publisher.msgs])
v = new_verifier()
w = sign()
show('B15', 'withheld message arrives late', verify(w, T0 + 5 * S, v), 'EXPIRED')
show('B15', 'same message after verifier clock steps back 5 s', verify(w, T0, v), 'OK')

print('-- age 只在 callback 開頭取樣')
v = new_verifier()
real = v._backend.verify


def slow(*args):
    time.sleep(2)
    v.clk.ns += 2 * S
    return real(*args)


v._backend.verify = slow
t0 = time.monotonic()
e = verify(sign(), T0, v)
show('B16', f'injected 2 s stall inside verify (wall {time.monotonic() - t0:.1f} s)', e, 'OK')

print('-- signer 極值')
for cid, kw, label in (('B17', dict(ttl=-1), 'ttl_ms=-1'), ('B17', dict(ttl=2**32), 'ttl_ms=2^32'),
                       ('B18', dict(stamp=(2**31 - 1) * S), 'stamp=2^31-1 s (2038-01-19)'),
                       ('B18', dict(stamp=2**31 * S), 'stamp=2^31 s')):
    print(f'{cid:4} signer {label}: {"published" if sign(**kw) else "DROPPED (nothing published)"}')
rclpy.shutdown()
print('BOUNDARY', 'UNEXPECTED RESULT' if FAIL else 'all results as expected')
sys.exit(int(FAIL))
