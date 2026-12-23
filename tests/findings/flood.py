"""P1-15 用：不持私鑰，持續發佈 digest 錯誤的 SignedTwist，直到收到 SIGINT。"""
import signal
import time

import rclpy
from rclpy.serialization import serialize_message
from ros2_pqc_interfaces.msg import SignedTwist

from lib import KID, SRC, qos

stop = []
rclpy.init()
signal.signal(signal.SIGINT, lambda *_: stop.append(1))
n = rclpy.create_node('flooder')
pub = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos(10))
m = SignedTwist(payload_version=1, payload_schema='ros2_pqc.twist.v1', ttl_ms=500, source_id=SRC, key_id=KID,
                sig_scheme=1, hash_scheme=1, payload_digest=[0] * 32, signature=[0] * 2420)
m.source_stamp = n.get_clock().now().to_msg()
raw, sent, t0 = serialize_message(m), 0, time.monotonic()
while not stop:
    for _ in range(20):
        pub.publish(raw)
    sent += 20
    if sent % 1000 == 0:
        print(f'sent={sent} {sent / (time.monotonic() - t0):.0f}/s', flush=True)
    time.sleep(0.0005)
