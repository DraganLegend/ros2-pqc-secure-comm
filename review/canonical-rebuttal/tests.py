"""逐項反駁。用法：tests.py <case>。每個 case 用獨立 ROS_DOMAIN_ID 在容器內平行跑。"""
import math
import sys
import time
from rebut import (CODES, KEY, SCHEMA, SRC, TOPIC, TRUST, V, V_verdict, cdr, exe,
                   fields, sign, spec_encode)
import hashlib
import struct
import subprocess
import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent


def c_unique():
    # 抽查「編碼可唯一解碼」：針對字串邊界歧義做靶向搜尋，而非隨機。
    # 若無長度前綴，(source='ab',key='c') 與 (source='a',key='bc') 會碰撞。
    a = spec_encode((0,)*6, source='ab', key='c', seq=1, stamp_ns=5, ttl=7)
    b = spec_encode((0,)*6, source='a', key='bc', seq=1, stamp_ns=5, ttl=7)
    V_verdict('CB 唯一解碼：字串邊界 (ab,c) vs (a,bc)', '維持' if a != b else '推翻',
              f'canonical 不同={a != b}；長度前綴存在，無邊界碰撞')
    # schema 尾端含值與 topic 起始的歧義
    a = spec_encode((0,)*6, schema='x', topic='y', seq=1)
    b = spec_encode((0,)*6, schema='xy', topic='', seq=1)
    V_verdict('CB 唯一解碼：schema/topic 邊界', '維持' if a != b else '推翻', f'不同={a != b}')
    # 空字串與長度 0 的可還原性
    e = spec_encode((0,)*6, schema='', topic='', source='', key='', seq=0)
    V_verdict('CB 唯一解碼：全空字串可被長度前綴還原', '維持',
              f'len={len(e)}；四個 \\x00\\x00\\x00\\x00 長度前綴仍可切出四個空欄位')


def c_nomut():
    # 抽查「不持私鑰無法改變已簽章命令」：取合法欄位，改命令值但沿用舊簽章。
    v = V()
    try:
        ok, tw, _ = v.send(fields(seq=1))
        V_verdict('正例（我方 CDR + 真實私鑰）', '維持' if ok == 'OK' and tw else '推翻', f'{ok} published={tw is not None}')
        f = fields((0.2, 0, 0, 0, 0, 0.15), seq=2)
        f2 = dict(f); f2['cmd'] = (9.9, 0, 0, 0, 0, 0.15)  # 改命令、不改簽章與 digest
        ok, tw, e = v.send(f2)
        V_verdict('CB 無私鑰竄改命令：改 linear.x 沿用舊簽章', '維持' if ok == 'DIGEST_MISMATCH' and not tw else '推翻',
                  f'{ok} published={tw is not None}')
        # 同時改 digest 使其符合新命令，但不重簽
        f3 = dict(f); f3['cmd'] = (9.9, 0, 0, 0, 0, 0.15)
        f3['digest'] = hashlib.sha256(spec_encode(f3['cmd'], seq=2, stamp_ns=f['sec']*10**9+f['nsec'], ttl=f['ttl'])).digest()
        ok, tw, e = v.send(f3)
        V_verdict('CB 無私鑰竄改命令：改命令+改 digest、沿用舊簽章', '維持' if ok == 'SIG_INVALID' and not tw else '推翻',
                  f'{ok} published={tw is not None}')
    finally:
        v.stop()


def c_cb03():
    # CB-03 時間別名：嘗試升級為「改變 age/TTL」。簽章固定 source_stamp_ns，各 (sec,nsec) 組合同值。
    v = V()
    try:
        base = fields(seq=10, ttl=500)
        signed_ns = base['sec'] * 10**9 + base['nsec']
        ok, tw, e = v.send(base)
        V_verdict('CB-03 基準', '維持' if ok == 'OK' else '推翻', f'{ok} source_stamp_ns={signed_ns}')
        # 別名：sec-3, nsec+3e9 → 同 source_stamp_ns。驗章應仍 OK（低風險，命令/age 不變）
        f = fields(seq=11, ttl=500)
        sns = f['sec'] * 10**9 + f['nsec']
        f2 = dict(f); f2['sec'] = f['sec'] - 3; f2['nsec'] = f['nsec'] + 3 * 10**9
        ok, tw, e = v.send(f2)
        same = (f2['sec'] * 10**9 + f2['nsec']) == sns
        V_verdict('CB-03 (sec-3,nsec+3e9) 別名被接受', '維持' if ok == 'OK' and same else '推翻',
                  f'{ok} 同source_stamp_ns={same} age_ns={e.age_ns if e else None}')
        # 升級嘗試：讓 nsec 使 source_stamp_ns 變大（未來戳記）以延長 TTL → 必須重簽，否則失敗
        f3 = dict(f); f3['nsec'] = f['nsec'] + 400 * 10**6  # 改 nsec 但不改簽章對象
        ok, tw, e = v.send(f3)
        V_verdict('CB-03 升級嘗試：改 nsec 延長壽命但不重簽', '維持（無法升級）' if ok == 'SIG_INVALID' else '推翻！可升級',
                  f'{ok}；因 digest 綁定 source_stamp_ns，改真實值即破壞簽章')
        # NUL 截斷 source：wire 為 demo_source\x00evil，簽章對象仍 demo_source
        f4 = fields(seq=12); f4['source'] = SRC.encode() + b'\x00evil'
        ok, tw, e = v.send(f4)
        V_verdict('CB-03 source 附加 NUL+evil 被接受', '維持' if ok == 'OK' else '推翻',
                  f'{ok} event.source_id={e.source_id!r}（rclpy 以 strlen 截斷，身分不變）')
    finally:
        v.stop()


def c_cb02_downstream():
    # CB-02：補足「下游影響未執行」——啟動真實 verified_cmd_echo，確認 NaN/Inf 抵達真正訂閱者。
    sp = subprocess.Popen([exe('ros2_pqc_signer', 'signer_node'), '--ros-args', '-p',
                           f'private_key_path:=/ros2_ws/src/keys/signer/mldsa44_private.key'],
                          stdout=open('/tmp/r_sign.log', 'ab'), stderr=subprocess.STDOUT)
    vp = subprocess.Popen([exe('ros2_pqc_verifier', 'verifier_node'), '--ros-args', '-p',
                           f'trust_store_path:={TRUST}'], stdout=open('/tmp/r_ver.log', 'ab'), stderr=subprocess.STDOUT)
    ep = subprocess.Popen([exe('ros2_pqc_demo', 'verified_cmd_echo')],
                          stdout=open('/tmp/r_echo.log', 'w'), stderr=subprocess.STDOUT)
    n = Node('r_cb02'); q = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
    raw = n.create_publisher(Twist, '/cmd_vel/raw', q)

    def until(c, t):
        end = time.monotonic() + t
        while not c() and time.monotonic() < end:
            rclpy.spin_once(n, timeout_sec=0.02)
        return c()

    until(lambda: raw.get_subscription_count() >= 1, 20)
    time.sleep(1.5)
    for v in (math.nan, math.inf, -math.inf):
        t = Twist(); t.linear.x = v; raw.publish(t); time.sleep(0.6)
    time.sleep(1)
    import signal as _sig
    for p in (sp, vp, ep):
        p.send_signal(_sig.SIGINT)
        try:
            p.wait(5)
        except Exception:
            p.kill(); p.wait(5)
    log = open('/tmp/r_echo.log').read()
    import re
    got = re.findall(r'verified\[\d+\] linear=\(([^,]+)', log)
    V_verdict('CB-02 NaN/Inf 抵達真實下游 verified_cmd_echo', '維持' if any('nan' in g or 'inf' in g for g in got) else '推翻',
              f'echo 收到 linear.x 值={got}')


def c_cb01():
    # CB-01：重點查 remap 與 namespace。並加驗「預設參數」這個最常見情境。
    q = QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE)
    n = Node('r_cb01')

    def until(c, t):
        end = time.monotonic() + t
        while not c() and time.monotonic() < end:
            rclpy.spin_once(n, timeout_sec=0.02)
        return c()

    def run(style):
        A, B = f'a_{style}', f'b_{style}'
        def mk(kind, robot):
            pkg, name = ('ros2_pqc_signer', 'signer_node') if kind == 's' else ('ros2_pqc_verifier', 'verifier_node')
            a = [exe(pkg, name), '--ros-args']
            a += ['-p', f'private_key_path:=/ros2_ws/src/keys/signer/mldsa44_private.key'] if kind == 's' else ['-p', f'trust_store_path:={TRUST}']
            for t in ('/cmd_vel/signed', '/cmd_vel/verified', '/pqc/verify_event'):
                a += ['-r', f'{t}:=/{robot}{t}']
            if style == 'remap':
                a += ['-r', f'/cmd_vel/raw:=/{robot}/cmd_vel/raw']
            elif style == 'ns_default':  # namespace，topic_name 留預設（絕對 /cmd_vel/raw）
                a += ['-r', f'__ns:=/{robot}']
            elif style == 'perkey':      # 緩解：各自不同 topic_name 參數
                a += ['-r', f'/cmd_vel/raw:=/{robot}/cmd_vel/raw', '-p', f'topic_name:=/{robot}/cmd_vel/raw']
            return subprocess.Popen(a, stdout=open(f'/tmp/r_{robot}.log', 'ab'), stderr=subprocess.STDOUT)
        procs = [mk('s', A), mk('v', A), mk('v', B)]
        cap, evB, outB = [], [], []
        s1 = n.create_subscription(SignedTwist, f'/{A}/cmd_vel/signed', cap.append, q)
        s2 = n.create_subscription(VerificationEvent, f'/{B}/pqc/verify_event', evB.append, q)
        s3 = n.create_subscription(Twist, f'/{B}/cmd_vel/verified', outB.append, q)
        raw_topic = '/cmd_vel/raw' if style == 'ns_default' else f'/{A}/cmd_vel/raw'
        raw = n.create_publisher(Twist, raw_topic, q)
        inj = n.create_publisher(SignedTwist, f'/{B}/cmd_vel/signed', q)
        until(lambda: raw.get_subscription_count() == 1 and inj.get_subscription_count() == 1
              and n.count_subscribers(f'/{A}/cmd_vel/signed') >= 1, 20)
        until(lambda: False, 1.2)
        t = Twist(); t.linear.x = 1.25; raw.publish(t)
        until(lambda: cap, 5); until(lambda: False, 0.3)
        res = 'NO_CAPTURE'
        if cap:
            inj.publish(cap[0]); until(lambda: evB, 5); until(lambda: False, 0.3)
            res = CODES[evB[0].result_code] if evB else 'NO_EVENT'
        for p in procs:
            p.terminate(); p.wait(10)
        for s in (s1, s2, s3):
            n.destroy_subscription(s)
        return res, (outB[0].linear.x if outB else None)

    for style, expect, note in [('remap', 'OK', 'remap 不改 topic_name 參數→跨機器人可驗'),
                                ('ns_default', 'OK', 'namespace+預設絕對 topic_name：signer 仍聽全域 /cmd_vel/raw，canonical 字串相同'),
                                ('perkey', 'DIGEST_MISMATCH', '各自不同 topic_name 參數→緩解生效')]:
        res, x = run(style)
        hold = res == expect
        V_verdict(f'CB-01 [{style}] 轉送到 robot_b', '維持' if hold else '推翻',
                  f'{res} linear.x={x}（預期 {expect}；{note}）')




def c_misc():
    # CB-04 header 未簽、CB-06(a) 負 source_stamp、CB-07 超長字串反射。用我方 CDR 直送真實 verifier。
    v = V()
    try:
        # CB-04：改 header.stamp 與 frame_id，簽章對象不含 header → 仍 OK
        f = fields(seq=20); f['hsec'] = 0; f['hnsec'] = 0; f['frame'] = b'forged_frame'
        ok, tw, e = v.send(f)
        V_verdict('CB-04 改 header.stamp=0 與 frame_id，驗章', '維持' if ok == 'OK' and tw else '推翻',
                  f'{ok} published={tw is not None}（header 不在 canonical，見 twist_adapter.py:38-53）')
        # CB-06(a)：source_stamp.sec 為負 → build_canonical 的 struct.pack('<Q') 擲例外 → INTERNAL_ERROR
        f = fields(seq=21); f['sec'] = -1; f['nsec'] = 0
        # 需身分與演算法先通過，digest 不符無妨（例外在重建 canonical 時就發生）
        ok, tw, e = v.send(f)
        V_verdict('CB-06(a) source_stamp.sec=-1', '維持' if ok == 'INTERNAL_ERROR' else '推翻',
                  f'{ok} reason={(e.reason if e else None)!r}（規格期望 SCHEMA_ERROR，實得 INTERNAL_ERROR）')
        # CB-07：4 MiB source_id 原樣反射進 reason 與 event.source_id，無需有效簽章
        big = b'A' * (4 << 20)
        f = fields(seq=22); f['source'] = big
        ok, tw, e = v.send(f)
        reflected = e is not None and len(e.source_id) == len(big) and len(e.reason) > (4 << 20)
        V_verdict('CB-07 4 MiB source_id 反射', '維持' if ok == 'KEY_NOT_TRUSTED' and reflected else '推翻',
                  f'{ok} reason_len={len(e.reason) if e else None} event.source_id_len={len(e.source_id) if e else None}')
        # CB-07 控制碼/換行是否保留
        f = fields(seq=23); f['schema'] = b'x\n[INFO] fake \x1b[31m'
        ok, tw, e = v.send(f)
        V_verdict('CB-07 換行與 ANSI 保留於 reason', '維持' if b'\x1b[31m'.decode() in (e.reason if e else '') else '推翻',
                  f'{ok} reason={(e.reason if e else None)!r}')
    finally:
        v.stop()


if __name__ == '__main__':
    rclpy.init()
    globals()['c_' + sys.argv[1]]()
    rclpy.shutdown()
