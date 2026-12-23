"""可重排 MITM：夾在 signer 與 verifier 之間。轉發 /cmd_vel/signed -> /mitm/signed，
但扣住 go，先放行其後的 stop，30ms 後才放 go，製造到達順序反轉。不持私鑰，不改內容。"""
import time
import rclpy
from reb_common import SignedTwist, qos
rclpy.init(); n = rclpy.create_node('shim')
pub = n.create_publisher(SignedTwist, '/mitm/signed', qos(100))
held = {'go': None, 'release': 0.0}
def on(m):
    if m.command.linear.x > 0 and held['go'] is None:
        held['go'] = m                       # 扣住 go
    elif held['go'] is not None and m.sequence == held['go'].sequence + 1:
        pub.publish(m)                        # 先放 stop
        held['release'] = time.time() + 0.03  # 稍後再放 go
    else:
        pub.publish(m)
n.create_subscription(SignedTwist, '/cmd_vel/signed', on, qos())
while rclpy.ok():
    if held['release'] and time.time() >= held['release']:
        pub.publish(held['go']); held['go'] = None; held['release'] = 0.0
    try: rclpy.spin_once(n, timeout_sec=0.002)
    except Exception: break
