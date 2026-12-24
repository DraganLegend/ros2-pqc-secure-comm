#!/usr/bin/env python3
"""執行未改動的 SignerNode / VerifierNode，並套用「只改一個因素」的條件。

用法：node_host.py signer|verifier <輸出.npz> [ROS 參數...]
分段時間由產品的 ROS2_PQC_TIMING_DIR 記錄；這裡只補 DDS 接收時間與 GC 紀錄。

  H_GC=off          spin 前 gc.disable()
  H_EXEC=multi      MultiThreadedExecutor 取代 rclpy.spin 的 SingleThreadedExecutor
  H_EXEC=poll       不用 executor 與 wait set，主執行緒忙碌輪詢 take
  H_BEST_EFFORT=1   三個 topic 與 event 都改 BEST_EFFORT
  H_DEPTH=n         QoS depth
  H_PRECALL=1       spin 前先呼叫 50 次編碼、雜湊、簽章、驗章、組訊息與序列化，但不發佈
  H_NOCRYPTO=1      sign / verify 換成固定值
"""
import gc
import hashlib
import os
import signal
import sys

import numpy as np
import rclpy
from rclpy.executors import MultiThreadedExecutor
from rclpy.serialization import deserialize_message, serialize_message

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
from ros2_pqc_crypto.oqs_backend import OqsMlDsa44Backend

ROLE, OUT, ARGS = sys.argv[1], sys.argv[2], sys.argv[3:]


def build_node():
    if os.environ.get('H_NOCRYPTO'):
        OqsMlDsa44Backend.sign = lambda self, key, message: b'\0' * 2420
        OqsMlDsa44Backend.verify = lambda self, key, message, signature: True
    if ROLE == 'signer':
        from ros2_pqc_signer import signer_node as module
        cls = module.SignerNode
    else:
        from ros2_pqc_verifier import verifier_node as module
        cls = module.VerifierNode
    module.QoSProfile = common.qos_factory
    return cls()


def precall(node):
    from geometry_msgs.msg import Twist
    from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent
    for i in range(50):
        body = node._adapter.build_canonical_bytes(
            Twist(), topic_name='/cmd_vel/raw', source_id='demo_source', key_id='demo_mldsa44_key_1',
            source_stamp_ns=i, sequence=i, ttl_ms=500)
        digest = hashlib.sha256(body).digest()
        signature = b'\0' * 2420
        if ROLE == 'signer':
            signature = node._backend.sign(node._private_key, digest)
        else:
            key = node._trust_store.get_public_key(source_id='demo_source', key_id='demo_mldsa44_key_1', sig_scheme=1)
            node._backend.verify(key, digest, signature)
        msg = SignedTwist()
        msg.header.stamp = msg.source_stamp = node.get_clock().now().to_msg()
        msg.payload_digest, msg.signature = list(digest), list(signature)
        deserialize_message(serialize_message(msg), SignedTwist)
        deserialize_message(serialize_message(Twist()), Twist)
        serialize_message(VerificationEvent())


def poll(node, takes):
    sub = node._subscription
    while rclpy.ok():
        msg = takes.take(sub)
        if msg is not None:
            sub.callback(msg)


def main():
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    takes, gc_log = common.Takes(), common.GcLog()
    takes.install()
    rclpy.init(args=['x', '--ros-args'] + ARGS)
    node = build_node()
    if os.environ.get('H_PRECALL'):
        precall(node)
    if os.environ.get('H_GC') == 'off':
        gc.disable()
    offset = common.realtime_offset()
    kind = os.environ.get('H_EXEC', 'single')
    try:
        if kind == 'poll':
            poll(node, takes)
        elif kind == 'multi':
            rclpy.spin(node, executor=MultiThreadedExecutor())
        else:
            rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        np.savez(OUT, offset=[offset, common.realtime_offset()],
                 **{k: np.array(v) for k, v in {**takes.arrays(), **gc_log.arrays()}.items()})
        os.replace(OUT, OUT + '.done')
    os._exit(0)  # 資料已寫完；避開已知的關閉卡住（N-01）


main()
