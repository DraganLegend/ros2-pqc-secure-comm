"""An ordinary ROS 2 node, without anything of this repository: robot, or station SPEED, or seen."""
import sys
import time

import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
from std_msgs.msg import String
from std_srvs.srv import SetBool

role = sys.argv[1]
rclpy.init()
node = Node(role)


def say(*words):
    print(*words, flush=True)


def enable(request, answer):
    answer.success, answer.message = True, 'from robot'
    return answer


if role == 'robot':
    node.create_subscription(Twist, '/cmd_vel', lambda m: say('cmd', m.linear.x), 10)
    node.create_subscription(String, '/chat', lambda m: say('chat', m.data), 10)
    node.create_service(SetBool, '/enable', enable)
    say('up')
    rclpy.spin(node)
elif role == 'station':
    command, chat = node.create_publisher(Twist, '/cmd_vel', 10), node.create_publisher(String, '/chat', 10)
    client = node.create_client(SetBool, '/enable')
    asked = None
    say('up')
    while True:
        message = Twist()
        message.linear.x = float(sys.argv[2])
        command.publish(message)
        chat.publish(String(data=f'hello {sys.argv[2]}'))
        if asked is None and client.service_is_ready():
            asked = client.call_async(SetBool.Request(data=True))
        rclpy.spin_once(node, timeout_sec=0.05)
        if asked and asked.done():
            say('answer', asked.result().message)
            asked = False
else:
    end = time.monotonic() + 5
    while time.monotonic() < end:
        time.sleep(0.2)
    say('seen', sorted(set(node.get_node_names()) - {'seen'}))
