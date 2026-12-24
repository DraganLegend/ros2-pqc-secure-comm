"""攻擊者行程：attacker.py {raw|verified|flood|param} [--ros-args ...]。安全環境由呼叫端以環境變數決定。"""
import sys
import time

sys.path[:0] = ['/tests/findings']
import rclpy
from geometry_msgs.msg import Twist
from rcl_interfaces.srv import GetParameters
from rclpy.serialization import serialize_message
from ros2_pqc_interfaces.msg import SignedTwist

from lib import KID, SRC, qos, twist

action = sys.argv[1]
rclpy.init(args=sys.argv)
node = rclpy.create_node('verified_cmd_echo' if '--enclave' in sys.argv else 'rogue')
if '--enclave' in sys.argv:             # 證明憑證有效、已加入網路；否則「被擋下」可能只是沒連上
    got = []
    node.create_subscription(Twist, '/cmd_vel/verified', got.append, qos(10))
    end = time.monotonic() + 10
    while not got and time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=0.1)
    print('joined' if got else 'not joined', flush=True)
print('attacking', flush=True)
if action == 'param':
    client = node.create_client(GetParameters, '/ros2_pqc_verifier/get_parameters')
    if client.wait_for_service(8):
        future = client.call_async(GetParameters.Request(names=['use_sim_time']))
        rclpy.spin_until_future_complete(node, future, timeout_sec=3)
        print('answered' if future.done() else 'no reply', flush=True)
    else:
        print('service not visible', flush=True)
elif action == 'flood':
    pub = node.create_publisher(SignedTwist, '/cmd_vel/signed', qos(10))
    m = SignedTwist(payload_version=1, payload_schema='ros2_pqc.twist.v1', ttl_ms=500, source_id=SRC, key_id=KID,
                    sig_scheme=1, hash_scheme=1, payload_digest=[0] * 32, signature=[0] * 2420)
    m.source_stamp = node.get_clock().now().to_msg()
    raw, sent = serialize_message(m), 0
    while True:
        for _ in range(20):
            pub.publish(raw)
        sent += 20
        if sent % 5000 == 0:
            print(f'sent={sent} matched={pub.get_subscription_count()}', flush=True)
        time.sleep(0.0005)
else:
    value, topic = {'raw': (77, '/cmd_vel/raw'), 'verified': (88, '/cmd_vel/verified')}[action]
    pub = node.create_publisher(Twist, topic, qos(10))
    while True:
        pub.publish(twist(value))
        time.sleep(0.05)
