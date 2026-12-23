"""可控灌送者：expensive=digest對簽章錯(強迫驗章)；cheap=digest錯(驗章前被擋)。穩定速率灌送，不依賴看到 go。"""
import sys, time
import rclpy
from reb_common import SignedTwist, qos, signed
mode = sys.argv[1]
rclpy.init(); n = rclpy.create_node('flooder')
pub = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos(1000))
m = signed(10, forge=True)                 # digest 正確、簽章錯 -> 強迫完整驗章
if mode == 'cheap':
    m.payload_digest = [0] * 32            # digest 錯 -> verifier 在驗章前就 DIGEST_MISMATCH
import rclpy.serialization as S
raw = S.serialize_message(m)
while rclpy.ok():
    for _ in range(50):
        pub.publish(m)
    time.sleep(0.001)
