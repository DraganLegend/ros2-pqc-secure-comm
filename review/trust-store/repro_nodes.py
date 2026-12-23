"""節點層：啟動產品的 signer_node / verifier_node 執行檔，以 DDS 與它們互動。
用法：repro_nodes.py <scenario>；每個 scenario 使用不同 ROS_DOMAIN_ID。"""
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import rclpy
from geometry_msgs.msg import Twist
from rcl_interfaces.msg import Parameter, ParameterType, ParameterValue
from rcl_interfaces.srv import SetParameters
from rclpy.node import Node

from common import (KID, SRC, TOPIC, digest, entry, finish, keypair,
                    secret_key_for_zero_padded_public_key, show, sign, write_store)
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent

INST = '/ros2_ws/install'
CODES = ['OK', 'SCHEMA_ERROR', 'ALG_UNSUPPORTED', 'DIGEST_MISMATCH', 'SIG_INVALID', 'REPLAY', 'EXPIRED',
         'KEY_NOT_TRUSTED', 'INTERNAL_ERROR']


class Proc:
    def __init__(self, pkg, exe, *params, cwd=None, extra=(), env=None):
        args = [f'{INST}/{pkg}/lib/{pkg}/{exe}', '--ros-args', *extra]
        for p in params:
            args += ['-p', p]
        self.log = tempfile.NamedTemporaryFile('w+', suffix='.log')
        self.p = subprocess.Popen(args, stdout=self.log, stderr=subprocess.STDOUT, cwd=cwd,
                                  env={**os.environ, **(env or {})})

    def stop(self):
        self.p.send_signal(signal.SIGINT)
        self.p.wait(10)

    def text(self):
        return Path(self.log.name).read_text()


class Probe(Node):
    def __init__(self):
        super().__init__('probe')
        self.events, self.verified = [], []
        self.signed = self.create_publisher(SignedTwist, '/cmd_vel/signed', 10)
        self.rawp = self.create_publisher(Twist, '/cmd_vel/raw', 10)
        self.verp = self.create_publisher(Twist, '/cmd_vel/verified', 10)
        self.create_subscription(VerificationEvent, '/pqc/verify_event', self.events.append, 100)
        self.create_subscription(Twist, '/cmd_vel/verified', self.verified.append, 100)

    def until(self, cond, timeout=10.0):
        end = time.monotonic() + timeout
        while not cond() and time.monotonic() < end:
            rclpy.spin_once(self, timeout_sec=0.02)
        return cond()

    def settle(self, s=0.4):
        self.until(lambda: False, s)

    def wait_verifier(self, n=1):
        assert self.until(lambda: self.signed.get_subscription_count() == n
                          and self.count_publishers('/pqc/verify_event') == n), 'verifier discovery'
        self.settle(0.8)

    def wait_no_verifier(self):
        assert self.until(lambda: self.signed.get_subscription_count() == 0), 'verifier still visible'

    def send(self, sk, seq, src=SRC, kid=KID, claim_src=None, claim_kid=None, topic=TOPIC, scheme=1, n=1, x=9.9):
        m = SignedTwist()
        m.command.linear.x = x
        now = self.get_clock().now()
        dg = digest(m.command, now.nanoseconds, seq, src=src, kid=kid, topic=topic)
        m.payload_version, m.payload_schema = 1, 'ros2_pqc.twist.v1'
        m.source_stamp, m.sequence, m.ttl_ms = now.to_msg(), seq, 500
        m.source_id, m.key_id = claim_src or src, claim_kid or kid
        m.sig_scheme, m.hash_scheme = scheme, 1
        if claim_src or claim_kid:  # 改標身分時一併重算 digest，讓檢查走到驗章
            dg2 = digest(m.command, now.nanoseconds, seq, src=m.source_id, kid=m.key_id, topic=topic)
            m.payload_digest, m.signature = list(dg2), list(sign(sk, dg))
        else:
            m.payload_digest, m.signature = list(dg), list(sign(sk, dg))
        e0, v0 = len(self.events), len(self.verified)
        self.signed.publish(m)
        assert self.until(lambda: len(self.events) >= e0 + n), 'no verify_event'
        self.settle(0.2)
        res = [CODES[e.result_code] for e in self.events[e0:]]
        self.last_reason = self.events[-1].reason
        return (res[0] if n == 1 else res), len(self.verified) - v0


def setup(entries=None, pub=None):
    d = Path(tempfile.mkdtemp())
    pk, sk = keypair()
    (d / 'pub.key').write_bytes(pk if pub is None else pub)
    (d / 'priv.key').write_bytes(sk)
    return d, pk, sk, write_store(d, entries or [entry()])


def verifier(store, **kw):
    return Proc('ros2_pqc_verifier', 'verifier_node', f'trust_store_path:={store}', **kw)


def signer(d, **kw):
    return Proc('ros2_pqc_signer', 'signer_node', f'private_key_path:={d}/priv.key', **kw)


def s_controls(n):
    d, _, sk, st = setup([entry(), entry(src='src_b', kid='kb', pub='b.key'), entry(kid='off', enabled=False)])
    pkb, skb = keypair()
    (d / 'b.key').write_bytes(pkb)
    v = verifier(st)
    n.wait_verifier()
    show('正例', n.send(sk, 1), ('OK', 1))
    show('未知 key_id', n.send(sk, 2, kid='nope'), ('KEY_NOT_TRUSTED', 0))
    show('未知 source_id', n.send(sk, 3, src='nope'), ('KEY_NOT_TRUSTED', 0))
    show('停用的 key', n.send(sk, 4, kid='off'), ('KEY_NOT_TRUSTED', 0))
    show('A 的私鑰宣稱是 B', n.send(sk, 5, src='src_b', kid='kb'), ('SIG_INVALID', 0))
    show('A 的合法簽章改標成 B', n.send(sk, 6, claim_src='src_b', claim_kid='kb'), ('SIG_INVALID', 0))
    show('簽給另一個 topic', n.send(sk, 7, topic='/other/raw'), ('DIGEST_MISMATCH', 0))
    show('sig_scheme=0', n.send(sk, 8, scheme=0), ('ALG_UNSUPPORTED', 0))
    show('sig_scheme=2', n.send(sk, 9, scheme=2), ('ALG_UNSUPPORTED', 0))
    show('B 的正例', n.send(skb, 1, src='src_b', kid='kb'), ('OK', 1))
    v.stop()


def s_quoted_false(n):
    _, _, sk, st = setup([entry(enabled='false')])
    v = verifier(st)
    n.wait_verifier()
    show('TS-01 store 寫 enabled: \'false\'，驗章節點', n.send(sk, 1), ('OK', 1))
    v.stop()


def s_revoke(n):
    _, _, sk, st = setup()
    v = verifier(st)
    n.wait_verifier()
    show('TS-04 撤銷前', n.send(sk, 1), ('OK', 1))
    write_store(st.parent, [entry(enabled=False)])
    time.sleep(3)
    show('TS-04 enabled 改為 false 3 秒後，未重啟', n.send(sk, 2), ('OK', 1))
    write_store(st.parent, 'trusted_keys: []\n')
    show('TS-04 移除全部項目，未重啟', n.send(sk, 3), ('OK', 1))
    v.stop()
    n.wait_no_verifier()
    v = verifier(st)
    n.wait_verifier()
    show('TS-04 重啟後', n.send(sk, 4), ('KEY_NOT_TRUSTED', 0))
    v.stop()


def s_swap(n):
    d, _, sk, st = setup()
    v = verifier(st)
    n.wait_verifier()
    show('TS-04 原金鑰 sequence=100', n.send(sk, 100), ('OK', 1))
    pk2, sk2 = keypair()
    (d / 'pub.key').write_bytes(pk2)
    show('TS-04 只換公鑰檔：舊私鑰', n.send(sk, 101), ('SIG_INVALID', 0))
    show('TS-08 同 key_id 換鑰後，新 signer 從 sequence=0 開始', n.send(sk2, 0), ('REPLAY', 0))
    show('TS-04 新私鑰 sequence=101，未重啟、未改 store', n.send(sk2, 101), ('OK', 1))
    show('TS-04 verifier 日誌是否提到金鑰變更', 'key' in v.text().lower(), False)
    v.stop()


def s_empty_pub(n):
    _, _, _, st = setup(pub=b'')
    forged_sk = secret_key_for_zero_padded_public_key()
    old = bool(os.environ.get('OLD_WRAPPER'))
    v = verifier(st)
    n.wait_verifier()
    show(f'TS-03 公鑰檔 0 bytes，無私鑰的偽造指令（舊 wrapper={old}）', n.send(forged_sk, 1),
         ('OK', 1) if old else ('INTERNAL_ERROR', 0))
    print('           reason:', n.last_reason)
    v.stop()


def s_oracle(n):
    d, _, _, st = setup()
    v, s = verifier(st), signer(d)
    n.wait_verifier()
    assert n.until(lambda: n.rawp.get_subscription_count() == 1), 'signer discovery'
    n.settle(0.8)
    t = Twist()
    t.linear.x = 9.9
    n.rawp.publish(t)
    n.until(lambda: n.events and n.verified)
    show('TS-09 任意節點發布 /cmd_vel/raw', ([CODES[e.result_code] for e in n.events],
         [m.linear.x for m in n.verified]), (['OK'], [9.9]))
    ev = len(n.events)
    e = Proc('ros2_pqc_demo', 'verified_cmd_echo', env={'PYTHONUNBUFFERED': '1'})
    assert n.until(lambda: n.verp.get_subscription_count() == 2), 'echo discovery'
    n.settle(0.8)
    t.linear.x = 7.7
    n.verp.publish(t)
    n.until(lambda: '7.700' in e.text(), 5)
    show('TS-10 直接發布 /cmd_vel/verified：(下游收到, 新增 verify_event)',
         ('linear=(7.700' in e.text(), len(n.events) - ev), (True, 0))
    for p in (v, s, e):
        p.stop()


def s_two_verifiers(n):
    _, _, sk, st = setup()
    v1 = verifier(st, extra=['-r', '__node:=robot_a'])
    v2 = verifier(st, extra=['-r', '__node:=robot_b'])
    n.wait_verifier(2)
    show('TS-11 同一則簽章訊息、兩個 verifier', n.send(sk, 1, n=2), (['OK', 'OK'], 2))
    v1.stop()
    v2.stop()


def s_cwd(n):
    base = Path(tempfile.mkdtemp())
    pk, sk = keypair()
    (base / 'keys/trust').mkdir(parents=True)
    (base / 'keys/trust/pub.key').write_bytes(pk)
    write_store(base / 'keys/trust', [entry()])
    v = Proc('ros2_pqc_verifier', 'verifier_node', cwd=base)
    n.wait_verifier()
    show('TS-12 不給參數，從含 keys/trust 的 CWD 啟動', n.send(sk, 1), ('OK', 1))
    v.stop()


def s_perm_and_param(n):
    d, _, sk, st = setup()
    for f in (d, st, d / 'pub.key', d / 'priv.key'):
        f.chmod(0o777)
    v, s = verifier(st), signer(d)
    n.wait_verifier()
    show('TS-05 全部 0777 時仍接受', n.send(sk, 1), ('OK', 1))
    logs = v.text() + s.text()
    print('           兩個節點的完整日誌:', repr(logs))
    show('TS-05 日誌含 WARN/ERROR/perm', any(w in logs for w in ('WARN', 'ERROR', 'perm')), False)
    write_store(d, 'trusted_keys: []\n', 'empty.yaml')
    c = n.create_client(SetParameters, '/ros2_pqc_verifier/set_parameters')
    assert c.wait_for_service(10)
    f = c.call_async(SetParameters.Request(parameters=[Parameter(name='trust_store_path', value=ParameterValue(
        type=ParameterType.PARAMETER_STRING, string_value=str(d / 'empty.yaml')))]))
    assert n.until(f.done)
    show('TS-04 執行中 set trust_store_path 回報', f.result().results[0].successful, True)
    show('TS-04 set 之後舊金鑰', n.send(sk, 2), ('OK', 1))
    v.stop()
    s.stop()


def s_bad_store(n):
    _, _, sk, st = setup([entry(), entry(kid='x', scheme='RSA')])
    v = verifier(st)
    n.wait_verifier()
    show('對照：store 有一筆壞資料，節點存活且拒絕', (n.send(sk, 1), v.p.poll()), (('INTERNAL_ERROR', 0), None))
    print('           log:', v.text().strip())
    v.stop()


if __name__ == '__main__':
    rclpy.init()
    probe = Probe()
    globals()['s_' + sys.argv[1]](probe)
    probe.destroy_node()
    rclpy.shutdown()
    finish()
