"""Passes /cmd_vel_teleop on to /cmd_vel, with at most 0.3 m/s."""
import rclpy
from geometry_msgs.msg import Twist

rclpy.init()
node = rclpy.create_node('teleop_mux')
pub = node.create_publisher(Twist, '/cmd_vel', 1)


def on_command(m):
    m.linear.x = max(-0.3, min(0.3, m.linear.x))
    pub.publish(m)


node.create_subscription(Twist, '/cmd_vel_teleop', on_command, 1)
rclpy.spin(node)
