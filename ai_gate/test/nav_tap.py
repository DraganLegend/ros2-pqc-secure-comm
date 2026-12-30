"""Which of the speeds on the way from Nav2 to the base are there, and which of them are not zero? A test tool, runs with the identity of the robot's nodes.

Prints {topic: [messages, not zero]} of some seconds."""
import json, os, time

import rclpy
from geometry_msgs.msg import Twist

TOPICS = '/cmd_vel_nav', '/cmd_vel_smoothed', '/cmd_vel', '/base/cmd_vel'

rclpy.init()
node = rclpy.create_node('nav_tap', start_parameter_services=False)
count = {t: [0, 0] for t in TOPICS}


def listen(topic):
    def heard(m):
        count[topic][0] += 1
        count[topic][1] += bool(m.linear.x or m.linear.y or m.angular.z)
    node.create_subscription(Twist, topic, heard, 10)


for t in TOPICS:
    listen(t)
end = time.monotonic() + 8
while time.monotonic() < end:
    rclpy.spin_once(node, timeout_sec=0.1)
print(json.dumps(count), flush=True)
os._exit(0)
