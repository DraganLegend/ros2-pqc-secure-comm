"""T3：真實 SignerNode 在序號上限的行為。測試只把起始 _sequence 設到 2^64-2，其餘不變。"""
import rclpy
from common import *
from ros2_pqc_signer.signer_node import SignerNode
rclpy.init(args=['--ros-args', '-p', f'private_key_path:={KEYS}/signer/mldsa44_private.key'])
s, n = SignerNode(), rclpy.create_node('t3')
s._sequence = U64 - 1
got = []
n.create_subscription(SignedTwist, '/cmd_vel/signed', lambda m: got.append(m.sequence), qos())
pub = n.create_publisher(Twist, '/cmd_vel/raw', qos())
assert wait_until(n, lambda: pub.get_subscription_count() and n.count_publishers('/cmd_vel/signed')); time.sleep(1)
for _ in range(5):
    pub.publish(Twist())
    for _ in range(20): rclpy.spin_once(s, timeout_sec=0.005); rclpy.spin_once(n, timeout_sec=0.005)
r = Report()
r.check('送 5 筆 raw，實際簽出的序號', got, [U64 - 1, U64])
r.check('signer 內部 _sequence 停在 2^64', s._sequence, 2**64)
r.done()
