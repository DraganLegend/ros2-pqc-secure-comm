#!/usr/bin/env python3
"""確認計時關閉時行為與原始碼相同。

用法：check_off_identical.py code <原始 src> <新 src>     比對每個函式的位元組碼（不含行號）
      check_off_identical.py wire <輸出檔>               在已 source 的工作區執行一輪固定輸入
wire 模式固定時鐘並把 ML-DSA 簽章換成固定值（簽章本身有隨機成分），輸出 signer 發佈的
SignedTwist 全部欄位（經序列化再還原），以及 verifier 對 8 種輸入的事件欄位與發佈結果，供兩個版本逐位元比對輸出檔。
另以真正的 ML-DSA 簽章做一次通過與一次拒絕。
"""
import hashlib
import json
import os
import sys
import types
from pathlib import Path


def functions(code, prefix=''):
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            name = f'{prefix}{const.co_name}'
            plain = tuple(c.co_name if isinstance(c, types.CodeType) else c for c in const.co_consts)
            yield name, (const.co_code, plain, const.co_names, const.co_varnames)
            yield from functions(const, name + '.')


def compare_code(old_root, new_root):
    for path in sorted(Path(new_root).rglob('*.py')):
        rel = path.relative_to(new_root)
        old = Path(old_root) / rel
        if not old.exists():
            print('新檔案', rel)
            continue
        a, b = (dict(functions(compile(p.read_text(), str(rel), 'exec'))) for p in (old, path))
        changed = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
        if changed or old.read_bytes() != path.read_bytes():
            print('有改動', rel, '；位元組碼不同的函式：', changed or '無')


def wire(out):
    import rclpy
    from geometry_msgs.msg import Twist
    from rclpy.serialization import deserialize_message, serialize_message
    from rclpy.time import Time
    from ros2_pqc_interfaces.msg import SignedTwist
    from ros2_pqc_signer.signer_node import SignerNode
    from ros2_pqc_verifier.verifier_node import VerifierNode
    keys = os.environ.get('P3_KEYS', '/ros2_ws/src/keys')
    rclpy.init(args=['x', '--ros-args', '-p', f'private_key_path:={keys}/signer/mldsa44_private.key',
                     '-p', f'trust_store_path:={keys}/trust/trust_store.yaml'])
    signer, verifier = SignerNode(), VerifierNode()
    clock = types.SimpleNamespace(now=lambda: Time(nanoseconds=1_800_000_000_123_456_789))
    signer.get_clock = verifier.get_clock = lambda: clock
    sent, real_sign = [], signer._backend.sign
    signer._publisher = types.SimpleNamespace(publish=sent.append) if not os.environ.get('ROS2_PQC_TIMING_DIR') else signer._publisher
    if os.environ.get('ROS2_PQC_TIMING_DIR'):
        # 計時版已包住 publish；改由包裝前的底層函式攔截，仍會經過計時程式。
        timed = signer._publisher.publish
        signer._publisher.publish = lambda msg: (sent.append(msg), timed(msg))[1]
    events, verified = [], []
    for name, sink in (('_event_publisher', events), ('_verified_publisher', verified)):
        publisher = getattr(verifier, name)
        inner = publisher.publish
        publisher.publish = lambda msg, inner=inner, sink=sink: (sink.append(msg), inner(msg))[1]

    def send(x):
        msg = Twist()
        msg.linear.x, msg.angular.z = x, 0.1
        signer._subscription.callback(msg)
        return sent[-1]

    def receive(msg):
        verifier._subscription.callback(msg)
        e = events[-1]
        return [e.ok, e.result_code, e.reason, e.sequence, e.age_ns, e.source_id, e.key_id, len(verified)]

    result = {'real_ok': receive(send(1.0)), 'real_replay': receive(sent[-1])}
    signer._backend.sign = lambda key, digest: hashlib.shake_256(key + digest).digest(2420)
    # CDR 對齊用的填充位元組沒有初始化，同一版本重跑也會不同，所以比對還原後的全部欄位。
    result['signed_fields_sha256'] = [
        hashlib.sha256(repr(deserialize_message(serialize_message(send(float(i))), SignedTwist)).encode()).hexdigest()
        for i in range(5)]
    signer._backend.sign = real_sign
    changes = {'version': ('payload_version', 9), 'schema': ('payload_schema', 'x'), 'algorithm': ('sig_scheme', 7),
               'key': ('key_id', 'nobody'), 'digest': ('sequence', 999), 'signature': ('signature', [0] * 2420)}
    for name, (field, value) in changes.items():
        msg = send(2.0)
        setattr(msg, field, value)
        result[name] = receive(msg)
    clock.now = lambda: Time(nanoseconds=1_800_000_001_000_000_000)
    late = sent[-1]
    late.signature = list(real_sign(signer._private_key, bytes(late.payload_digest)))
    result['expired'] = receive(late)
    Path(out).write_text(json.dumps(result, indent=1, ensure_ascii=False) + '\n')
    os._exit(0)


if sys.argv[1] == 'code':
    compare_code(*sys.argv[2:4])
else:
    wire(sys.argv[2])
