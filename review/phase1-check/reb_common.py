"""反駁測試共用工具（精簡自對方 review/replay/common.py，使本目錄可獨立執行）。
用產品自己的 TwistAdapter 與 OqsMlDsa44Backend 組出 SignedTwist，並啟動真實節點。"""
import hashlib, signal, subprocess, time
import rclpy
from geometry_msgs.msg import Twist
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
from ros2_pqc_crypto.adapters import TwistAdapter
from ros2_pqc_crypto.oqs_backend import OqsMlDsa44Backend
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent

KEYS = '/tmp/reb-keys'
U64 = 2**64 - 1
NAMES = {0: 'OK', 1: 'SCHEMA', 2: 'ALG', 3: 'DIGEST_MISMATCH', 4: 'SIG_INVALID',
         5: 'REPLAY', 6: 'EXPIRED', 7: 'KEY_NOT_TRUSTED', 8: 'INTERNAL_ERROR'}
BACKEND = OqsMlDsa44Backend()


def qos(depth=1000):
    return QoSProfile(reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST, depth=depth)


def digest(m, topic='/cmd_vel/raw'):
    ns = m.source_stamp.sec * 10**9 + m.source_stamp.nanosec
    return hashlib.sha256(TwistAdapter().build_canonical_bytes(
        m.command, topic_name=topic, source_id=m.source_id, key_id=m.key_id,
        source_stamp_ns=ns, sequence=m.sequence, ttl_ms=m.ttl_ms)).digest()


def signed(seq, x=0.0, source='demo_source', key='demo_mldsa44_key_1', topic='/cmd_vel/raw',
           ttl=60000, age_s=0.0, forge=False, keyfile=KEYS + '/signer/mldsa44_private.key'):
    m = SignedTwist()
    m.command = Twist(); m.command.linear.x = float(x)
    m.payload_version, m.payload_schema = 1, 'ros2_pqc.twist.v1'
    ns = time.time_ns() - int(age_s * 1e9)
    m.source_stamp.sec, m.source_stamp.nanosec = ns // 10**9, ns % 10**9
    m.sequence, m.ttl_ms, m.source_id, m.key_id = seq, ttl, source, key
    m.sig_scheme = m.hash_scheme = 1
    d = digest(m, topic)
    m.payload_digest = list(d)
    m.signature = [7] * 2420 if forge else list(BACKEND.sign(open(keyfile, 'rb').read(), d))
    return m


def start(pkg, exe, *ros_args, log=None):
    path = f'/ros2_ws/install/{pkg}/lib/{pkg}/{exe}'
    out = open(log, 'w') if log else subprocess.DEVNULL
    return subprocess.Popen([path, '--ros-args', *ros_args], stdout=out, stderr=subprocess.STDOUT)


def verifier(*extra, window=64, log=None):
    return start('ros2_pqc_verifier', 'verifier_node', '-p', f'trust_store_path:={KEYS}/trust/trust_store.yaml',
                 '-p', f'replay_window_size:={window}', *extra, log=log)


def signer(*extra, log=None):
    return start('ros2_pqc_signer', 'signer_node', '-p', f'private_key_path:={KEYS}/signer/mldsa44_private.key',
                 *extra, log=log)


def stop(*procs):
    for p in procs:
        try: p.send_signal(signal.SIGINT)
        except Exception: pass
    for p in procs:
        try: p.wait(timeout=10)
        except Exception: pass


def wait_until(node, cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond(): return True
        rclpy.spin_once(node, timeout_sec=0.01)
    return cond()


def setup_keys():
    import yaml
    from ros2_pqc_crypto.generate_demo_keys import generate_demo_keys
    import os
    if not os.path.exists(KEYS):
        generate_demo_keys(keys_dir=KEYS, source_id='demo_source', key_id='demo_mldsa44_key_1', overwrite=True)
        p = f'{KEYS}/trust/trust_store.yaml'
        d = yaml.safe_load(open(p)); base = d['trusted_keys'][0]
        d['trusted_keys'] += [dict(base, key_id='alias_key'), dict(base, source_id='source_b')]
        yaml.safe_dump(d, open(p, 'w'))


class Report:
    def __init__(self): self.bad = 0
    def check(self, label, got, want):
        ok = got == want; self.bad += not ok
        print(f"{'AS-EXPECTED' if ok else 'UNEXPECTED '} | {label} | got={got} expected={want}", flush=True)
    def done(self):
        print(f'unexpected={self.bad}', flush=True); raise SystemExit(1 if self.bad else 0)
