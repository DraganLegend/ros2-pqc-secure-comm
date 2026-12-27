"""A device for the tests that is connected all the time, like a real one:  device.py send|listen NODE_NAME TOPIC [stamped]

send: each line on stdin sets what is sent from then on: "X HZ", or six numbers and HZ, or "quiet". It answers with the time
(CLOCK_MONOTONIC) of the first message with the new speed. listen: prints the time and the speed of every message.
"""
import json, sys, threading, time

import rclpy
from geometry_msgs.msg import Twist, TwistStamped

what, name, topic, *more = sys.argv[1:]
stamped = 'stamped' in more
kind = TwistStamped if stamped else Twist
rclpy.init(args=['x', '--ros-args', '--log-level', 'fatal', '--disable-rosout-logs', '--disable-external-lib-logs'])
node = rclpy.create_node(name, start_parameter_services=False)


def listen():
    def on_message(m):
        t = m.twist if stamped else m
        print(json.dumps([time.monotonic(), [t.linear.x, t.linear.y, t.linear.z, t.angular.x, t.angular.y, t.angular.z]]), flush=True)
    node.create_subscription(kind, topic, on_message, 1)
    print('ready', flush=True)
    while True:
        rclpy.spin_once(node)


def send():
    pub, now = node.create_publisher(kind, topic, 1), [None, 1.0]
    changed = threading.Event()

    def read():
        for line in sys.stdin:
            *speed, hz = line.split() if line.strip() != 'quiet' else (None, 1)
            now[:] = [None if speed == [None] else [float(x) for x in speed], float(hz)]
            changed.set()
    end = time.monotonic() + 15
    while not pub.get_subscription_count() and time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=0.05)
    time.sleep(0.5)
    print('ready' if pub.get_subscription_count() else 'nobody listens', flush=True)
    threading.Thread(target=read, daemon=True).start()
    while True:
        new = changed.is_set()
        changed.clear()
        speed, hz = now
        t0 = time.monotonic()
        if speed is not None:
            m = kind()
            t = m.twist if stamped else m
            x, y, z, a, b, c = speed if len(speed) == 6 else [speed[0], 0.0, 0.0, 0.0, 0.0, 0.0]
            t.linear.x, t.linear.y, t.linear.z, t.angular.x, t.angular.y, t.angular.z = x, y, z, a, b, c
            pub.publish(m)
        if new:
            print(t0, flush=True)
        changed.wait(1 / hz)


{'send': send, 'listen': listen}[what]()
