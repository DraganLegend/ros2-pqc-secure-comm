"""共用工具：獨立 CDR 編碼器、依文件重寫的 canonical 編碼器、對真實 verifier_node 的測試架。"""
import hashlib, os, struct, subprocess, sys, time, warnings
warnings.filterwarnings('ignore')
import oqs
import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent

WS = '/ros2_ws'
KEYS = f'{WS}/src/keys'
TRUST = f'{KEYS}/trust/trust_store.yaml'
SCHEMA, TOPIC = 'ros2_pqc.twist.v1', '/cmd_vel/raw'
SRC, KEY = 'demo_source', 'demo_mldsa44_key_1'
CODES = ['OK', 'SCHEMA_ERROR', 'ALG_UNSUPPORTED', 'DIGEST_MISMATCH', 'SIG_INVALID', 'REPLAY',
         'EXPIRED', 'KEY_NOT_TRUSTED', 'INTERNAL_ERROR']
TTL = 0xFFFFFFFF


def spec_encode(cmd6, *, version=1, schema=SCHEMA, topic=TOPIC, source=SRC, key=KEY, stamp_ns=0, seq=0, ttl=TTL):
    """只依 docs/message_spec_zh.md 第 86-113 行撰寫，不匯入產品的 TwistAdapter。"""
    s = lambda v: len(v.encode()).to_bytes(4, 'little') + v.encode()
    return (bytes([version]) + s(schema) + s(topic) + s(source) + s(key)
            + stamp_ns.to_bytes(8, 'little') + seq.to_bytes(8, 'little') + ttl.to_bytes(4, 'little')
            + b''.join(struct.pack('<d', v) for v in cmd6))


def sign(digest, path=f'{KEYS}/signer/mldsa44_private.key'):
    with oqs.Signature('ML-DSA-44', secret_key=open(path, 'rb').read()) as s:
        return s.sign(digest)


def signed_fields(cmd6=(0.2, 0, 0, 0, 0, 0.15), *, seq, stamp=None, ttl=TTL, source=SRC, topic=TOPIC):
    """合法 signer 會送出的欄位（bytes 層級，字串不含結尾 NUL）。"""
    ns = time.time_ns() if stamp is None else stamp
    d = hashlib.sha256(spec_encode(cmd6, seq=seq, stamp_ns=ns, ttl=ttl, source=source, topic=topic)).digest()
    return dict(hsec=ns // 10**9, hnsec=ns % 10**9, frame=b'', cmd=tuple(map(float, cmd6)), version=1,
                schema=SCHEMA.encode(), sec=ns // 10**9, nsec=ns % 10**9, seq=seq, ttl=ttl,
                source=source.encode(), key=KEY.encode(), sig_scheme=1, hash_scheme=1,
                digest=d, signature=sign(d))


def cdr(f, offsets=None):
    """手寫 SignedTwist 的 CDR little-endian 編碼；offsets 會收集各長度欄位的位置。"""
    b = bytearray()

    def al(n):
        while len(b) % n:
            b.append(0)

    def p(fmt, n, v):
        al(n)
        b.extend(struct.pack(fmt, v))

    def st(name):
        al(4)
        if offsets is not None:
            offsets[name] = len(b) + 4
        v = f[name] + b'\0'
        b.extend(struct.pack('<I', len(v)) + v)

    p('<i', 4, f['hsec']); p('<I', 4, f['hnsec']); st('frame')
    for v in f['cmd']:
        p('<d', 8, v)
    b.append(f['version']); st('schema')
    p('<i', 4, f['sec']); p('<I', 4, f['nsec']); p('<Q', 8, f['seq']); p('<I', 4, f['ttl'])
    st('source'); st('key')
    b.append(f['sig_scheme']); b.append(f['hash_scheme'])
    for name in ('digest', 'signature'):
        al(4)
        if offsets is not None:
            offsets[name] = len(b) + 4
        b.extend(struct.pack('<I', len(f[name])) + f[name])
    return b'\0\1\0\0' + bytes(b)


def exe(pkg, name):
    return f'{WS}/install/{pkg}/lib/{pkg}/{name}'


class Rig(Node):
    """啟動未修改的 verifier_node 子程序，並以 topic 與它互動。"""

    def __init__(self, trust=TRUST, log='/tmp/verifier.log'):
        super().__init__('canon_rig')
        q = QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE)
        self.pub = self.create_publisher(SignedTwist, '/cmd_vel/signed', q)
        self.events, self.verified = [], []
        self.create_subscription(VerificationEvent, '/pqc/verify_event', self.events.append, q)
        self.create_subscription(Twist, '/cmd_vel/verified', self.verified.append, q)
        self.trust, self.log = trust, open(log, 'ab')
        self.deaths = 0
        self.start()

    def start(self):
        self.proc = subprocess.Popen([exe('ros2_pqc_verifier', 'verifier_node'), '--ros-args', '-p',
                                      f'trust_store_path:={self.trust}'], stdout=self.log, stderr=self.log)
        self.until(lambda: self.pub.get_subscription_count() == 1
                   and self.count_publishers('/pqc/verify_event') == 1
                   and self.count_publishers('/cmd_vel/verified') == 1, 20)
        self.spin(0.5)

    def until(self, cond, timeout):
        end = time.monotonic() + timeout
        while not cond() and time.monotonic() < end:
            rclpy.spin_once(self, timeout_sec=0.02)
        return cond()

    def spin(self, sec):
        self.until(lambda: False, sec)

    def alive(self):
        return self.proc.poll() is None

    def send(self, raw, timeout=2.0, settle=0.03):
        """回傳 (event 或 None, verified Twist 或 None)。"""
        self.events.clear(); self.verified.clear()
        self.pub.publish(raw)
        self.until(lambda: self.events or not self.alive(), timeout)
        self.spin(settle)
        return (self.events[0] if self.events else None), (self.verified[0] if self.verified else None)

    def mem(self, key='VmHWM'):
        for line in open(f'/proc/{self.proc.pid}/status'):
            if line.startswith(key):
                return int(line.split()[1]) // 1024

    def stop(self):
        if self.alive():
            self.proc.terminate()
            self.proc.wait(10)


def show(ev, tw=None):
    if ev is None:
        return 'NO EVENT'
    r = ev.reason if len(ev.reason) < 90 else ev.reason[:60] + f'...({len(ev.reason)} chars)'
    return f'{CODES[ev.result_code]} published={tw is not None} reason={r!r}'
