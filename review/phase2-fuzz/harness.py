"""在同一行程內驅動未修改的 VerifierNode._on_signed_twist：真 TrustStore、ReplayWindow、TwistAdapter、
liboqs 驗章；只替換時鐘與兩個 publisher。金鑰在執行時產生，只存在暫存目錄與記憶體。"""
import array, os, struct, tempfile, warnings
warnings.filterwarnings('ignore')
import oqs
import rclpy
import yaml
from geometry_msgs.msg import Twist
from rclpy.time import Time
from ros2_pqc_interfaces.msg import SignedTwist

import spec
from spec import Msg, replace

AXES = [(p, a) for p in ('linear', 'angular') for a in 'xyz']


def bits(x):
    return struct.unpack('<Q', struct.pack('<d', x))[0]


def dbl(b):
    return struct.unpack('<d', struct.pack('<Q', b))[0]


def fill_twist(t, cmd):
    for (p, a), b in zip(AXES, cmd):
        setattr(getattr(t, p), a, dbl(b))
    return t


def twist_bits(t):
    return tuple(bits(getattr(getattr(t, p), a)) for p, a in AXES)


def to_ros(m):
    r = SignedTwist()
    fill_twist(r.command, m.cmd)
    r.header.stamp.sec, r.header.stamp.nanosec, r.header.frame_id = m.hsec, m.hnsec, m.frame
    r.payload_version, r.payload_schema = m.version, m.schema
    r.source_stamp.sec, r.source_stamp.nanosec, r.sequence, r.ttl_ms = m.sec, m.nsec, m.seq, m.ttl
    r.source_id, r.key_id, r.sig_scheme, r.hash_scheme = m.source, m.key, m.sig_scheme, m.hash_scheme
    r.payload_digest, r.signature = array.array('B', m.digest), array.array('B', m.signature)
    return r


def from_ros(r):
    return Msg(cmd=twist_bits(r.command), sec=r.source_stamp.sec, nsec=r.source_stamp.nanosec, seq=r.sequence,
               ttl=r.ttl_ms, source=r.source_id, key=r.key_id, version=r.payload_version, schema=r.payload_schema,
               sig_scheme=r.sig_scheme, hash_scheme=r.hash_scheme, digest=bytes(r.payload_digest),
               signature=bytes(r.signature), hsec=r.header.stamp.sec, hnsec=r.header.stamp.nanosec,
               frame=r.header.frame_id)


class Keys:
    """兩把測試金鑰與簽章帳本。identities(prefix) 的五種身分涵蓋同鑰異名、異鑰、停用、未登錄。"""

    def __init__(self, epochs=1):
        self.dir = tempfile.mkdtemp(prefix='pqc_fuzz_')
        self.secret, self.ledger = [], set()
        for i in range(2):
            with oqs.Signature('ML-DSA-44') as s:
                open(f'{self.dir}/{i}.pub', 'wb').write(s.generate_keypair())
                self.secret.append(s.export_secret_key())
        self.trust, entries = {}, []
        for e in range(epochs):
            for source, key, enabled, kid in self.identities(e):
                if enabled is None:
                    continue
                self.trust[source, key] = (enabled, kid)
                entries.append(dict(source_id=source, key_id=key, sig_scheme='ML_DSA_44',
                                    public_key_path=f'{kid}.pub', enabled=enabled))
        self.store = f'{self.dir}/trust_store.yaml'
        with open(self.store, 'w') as fh:
            yaml.dump(dict(trusted_keys=entries), fh, Dumper=getattr(yaml, 'CSafeDumper', yaml.SafeDumper))

    @staticmethod
    def identities(epoch=0):
        a, b = f'A{epoch:04d}', f'B{epoch:04d}'
        return [(a, 'k1', True, 0), (b, 'k1', True, 0), (a, 'k2', True, 1), (a, 'k3', False, 0), (a, 'kX', None, 0)]

    def sign(self, m, kid, topic=spec.TOPIC):
        digest = spec.msg_digest(m, topic)
        with oqs.Signature('ML-DSA-44', secret_key=self.secret[kid]) as s:
            sig = s.sign(digest)
        self.ledger.add((kid, digest, sig))
        return replace(m, digest=digest, signature=sig)

    def signed(self, kid, digest, sig):
        return (kid, digest, sig) in self.ledger


class _Clock:
    ns = 0

    def now(self):
        return Time(nanoseconds=self.ns)


class _Pub:
    def __init__(self, name, log):
        self.name, self.log = name, log

    def publish(self, msg):
        self.log.append((self.name, twist_bits(msg) if isinstance(msg, Twist) else msg))


class Bench:
    def __init__(self, keys=None):
        from ros2_pqc_crypto.replay_window import ReplayWindow
        from ros2_pqc_verifier.verifier_node import VerifierNode
        self.keys = keys or Keys()
        if not rclpy.ok():
            rclpy.init(args=['--ros-args', '-p', f'trust_store_path:={self.keys.store}'])
        self.node, self.clock, self.log, self._window = VerifierNode(), _Clock(), [], ReplayWindow
        assert self.node._trust_store is not None and self.node._backend is not None
        self.node.get_clock = lambda: self.clock
        self.node._monotonic_ns = lambda: self.mono_ns
        self.node._verified_publisher = _Pub('verified', self.log)
        self.node._event_publisher = _Pub('event', self.log)

    def reset(self, window=1):
        """等同重啟，但就緒時刻設為 0：模擬時間從 T0 起算，不受真實啟動時間影響。"""
        self.node._replay_window = self._window(window)
        self.node._not_before_ns = self.node._clock_offset_ns = self.mono_ns = 0
        return spec.RefVerifier(self.keys.trust, self.keys.signed, window)

    def feed(self, ros_msg, now_ns, mono_ns=None):
        """mono_ns 省略時單調時鐘與系統時鐘同步前進，也就是時鐘沒有跳動。
        回傳 (event, [verified 的位元樣式])。每筆必須恰好一個 event；callback 拋例外會直接傳出。"""
        self.log.clear()
        self.clock.ns, self.mono_ns = now_ns, now_ns if mono_ns is None else mono_ns
        self.node._on_signed_twist(ros_msg)
        events = [v for n, v in self.log if n == 'event']
        assert len(events) == 1, f'{len(events)} events'
        return events[0], [v for n, v in self.log if n == 'verified']


def check(m, allowed, event, verified, now_ns=None):
    """每筆訊息都要成立的性質。now_ns 給定時一併檢查 age_ns（未來時間戳另由 P1-03 的測試處理）。"""
    names = [spec.NAMES[c] for c in allowed]
    assert event.result_code in allowed, f'model={names} product={spec.NAMES[event.result_code]} {event.reason[:200]!r}'
    assert event.ok == (event.result_code == spec.OK)
    assert verified == ([m.cmd] if event.ok else []), 'verified 內容或筆數與判定不符'
    assert (event.source_id, event.key_id, event.sequence) == (spec.shown(m.source), spec.shown(m.key), m.seq)
    if now_ns is not None and now_ns >= m.stamp_ns:
        assert event.age_ns == now_ns - m.stamp_ns
