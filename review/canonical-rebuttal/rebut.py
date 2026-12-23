"""canonical binary 報告的獨立反駁測試。不匯入產品 TwistAdapter；自寫 spec 編碼器與 CDR。
每個案例印 VERDICT 標籤 + 觀察。退出碼 0。"""
import hashlib
import math
import struct
import subprocess
import sys
import time
import warnings

warnings.filterwarnings('ignore')
import oqs
import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent
from rclpy.serialization import deserialize_message

WS = '/ros2_ws'
KEYS = f'{WS}/src/keys'
TRUST = f'{KEYS}/trust/trust_store.yaml'
SK = f'{KEYS}/signer/mldsa44_private.key'
SCHEMA, TOPIC, SRC, KEY = 'ros2_pqc.twist.v1', '/cmd_vel/raw', 'demo_source', 'demo_mldsa44_key_1'
CODES = ['OK', 'SCHEMA_ERROR', 'ALG_UNSUPPORTED', 'DIGEST_MISMATCH', 'SIG_INVALID', 'REPLAY',
         'EXPIRED', 'KEY_NOT_TRUSTED', 'INTERNAL_ERROR']


def spec_encode(cmd6, *, version=1, schema=SCHEMA, topic=TOPIC, source=SRC, key=KEY, stamp_ns=0, seq=0, ttl=500):
    """僅依 docs/message_spec_zh.md 欄位順序自行撰寫，驗證「唯一解碼」宣稱亦用它。"""
    s = lambda v: len(v.encode()).to_bytes(4, 'little') + v.encode()
    return (bytes([version]) + s(schema) + s(topic) + s(source) + s(key)
            + stamp_ns.to_bytes(8, 'little') + seq.to_bytes(8, 'little') + ttl.to_bytes(4, 'little')
            + b''.join(struct.pack('<d', v) for v in cmd6))


def sign(digest):
    with oqs.Signature('ML-DSA-44', secret_key=open(SK, 'rb').read()) as s:
        return s.sign(digest)


def exe(pkg, name):
    return f'{WS}/install/{pkg}/lib/{pkg}/{name}'


def cdr(f):
    """手寫 SignedTwist CDR（little-endian），字串尾帶 NUL，與 rclpy 序列化相容。"""
    b = bytearray()
    al = lambda n: b.extend(b'\0' * ((-len(b)) % n))

    def p(fmt, n, v):
        al(n); b.extend(struct.pack(fmt, v))

    def st(v):
        al(4); v = v + b'\0'; b.extend(struct.pack('<I', len(v)) + v)

    p('<i', 4, f['hsec']); p('<I', 4, f['hnsec']); st(f['frame'])
    for v in f['cmd']:
        p('<d', 8, v)
    b.append(f['version']); st(f['schema'])
    p('<i', 4, f['sec']); p('<I', 4, f['nsec']); p('<Q', 8, f['seq']); p('<I', 4, f['ttl'])
    st(f['source']); st(f['key'])
    b.append(f['sig_scheme']); b.append(f['hash_scheme'])
    for name in ('digest', 'signature'):
        al(4); b.extend(struct.pack('<I', len(f[name])) + f[name])
    return b'\0\1\0\0' + bytes(b)


def fields(cmd6=(0.2, 0.0, 0.0, 0.0, 0.0, 0.15), *, seq, stamp_ns=None, ttl=500, source=SRC, topic=TOPIC,
           hsec=None, hnsec=None, sec=None, nsec=None):
    ns = time.time_ns() if stamp_ns is None else stamp_ns
    d = hashlib.sha256(spec_encode(cmd6, seq=seq, stamp_ns=ns, ttl=ttl, source=source, topic=topic)).digest()
    return dict(hsec=ns // 10**9 if hsec is None else hsec, hnsec=ns % 10**9 if hnsec is None else hnsec,
                frame=b'', cmd=tuple(map(float, cmd6)), version=1, schema=SCHEMA.encode(),
                sec=ns // 10**9 if sec is None else sec, nsec=ns % 10**9 if nsec is None else nsec,
                seq=seq, ttl=ttl, source=source.encode(), key=KEY.encode(), sig_scheme=1, hash_scheme=1,
                digest=d, signature=sign(d))


class V(Node):
    """最小測試架：啟動一個未修改的 verifier_node，直接送 raw bytes 版本的 SignedTwist。"""

    def __init__(self, idx=0, extra_echo=False):
        super().__init__(f'rebut_rig_{idx}')
        q = QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE)
        self.pub = self.create_publisher(SignedTwist, '/cmd_vel/signed', q)
        self.ev, self.vr = [], []
        self.create_subscription(VerificationEvent, '/pqc/verify_event', self.ev.append, q)
        self.create_subscription(Twist, '/cmd_vel/verified', self.vr.append, q)
        self.log = open(f'/tmp/rebut_v{idx}.log', 'ab')
        self.p = subprocess.Popen([exe('ros2_pqc_verifier', 'verifier_node'), '--ros-args',
                                   '-p', f'trust_store_path:={TRUST}'], stdout=self.log, stderr=self.log)
        assert self.until(lambda: self.pub.get_subscription_count() == 1
                          and self.count_publishers('/pqc/verify_event') == 1, 20), 'verifier discovery'
        self.spin(0.5)

    def until(self, c, t):
        end = time.monotonic() + t
        while not c() and time.monotonic() < end:
            rclpy.spin_once(self, timeout_sec=0.02)
        return c()

    def spin(self, s):
        self.until(lambda: False, s)

    def send(self, f):
        self.ev.clear(); self.vr.clear()
        m = deserialize_message(cdr(f), SignedTwist)
        self.pub.publish(m)
        self.until(lambda: self.ev or self.p.poll() is not None, 3)
        self.spin(0.05)
        e = self.ev[0] if self.ev else None
        return (CODES[e.result_code] if e else 'NO_EVENT'), (self.vr[0] if self.vr else None), e

    def stop(self):
        if self.p.poll() is None:
            self.p.terminate(); self.p.wait(10)


def V_verdict(tag, verdict, detail):
    print(f'{verdict:9} {tag}\n           {detail}', flush=True)
