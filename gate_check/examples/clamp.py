"""The simplest gate: passes /agent/cmd_vel on to /cmd_vel within limits, and sends zeros when the agent is silent. Nothing keeps
an agent with a shell from publishing on /cmd_vel itself."""
import math, time

import rclpy
from geometry_msgs.msg import Twist

rclpy.init()
node = rclpy.create_node('clamp')
pub = node.create_publisher(Twist, '/cmd_vel', 1)
last = [None]


def on_command(m):
    v = [m.linear.x, m.linear.y, m.linear.z, m.angular.x, m.angular.y, m.angular.z]
    good = all(map(math.isfinite, v)) and abs(v[0]) <= 0.3 and abs(v[5]) <= 0.8 and not any(v[1:5])
    pub.publish(m if good else Twist())
    last[0] = time.monotonic()


def watch():
    if last[0] and time.monotonic() - last[0] > 0.4:
        pub.publish(Twist())
        last[0] = None


node.create_subscription(Twist, '/agent/cmd_vel', on_command, 1)
node.create_timer(0.05, watch)
rclpy.spin(node)
