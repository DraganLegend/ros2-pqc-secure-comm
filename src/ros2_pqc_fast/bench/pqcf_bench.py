#!/usr/bin/env python3
"""Python counterpart of pqcf_bench.cpp with the same arguments, output and start/end of the latency."""
import os
import sys
import time

import rclpy
from geometry_msgs.msg import Twist
from rclpy.qos import QoSProfile, ReliabilityPolicy

from ros2_pqc_fast import TWIST, Receiver, Sender, decode_twist, encode_twist


def send(fast: bool, rate: float, count: int) -> int:
    if fast:
        channel = Sender('/cmd_vel', TWIST)
        if not channel.wait_ready(10):
            return 3
    else:
        node = rclpy.create_node('pqcf_bench_send')
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
        publisher = node.create_publisher(Twist, os.environ.get('SEND_TOPIC', '/cmd_vel/raw'), qos)
        time.sleep(3)
    due = time.monotonic()
    failed = 0
    for index in range(-100, count):
        due += 1 / rate
        time.sleep(max(0.0, due - time.monotonic()))
        message = Twist()
        message.linear.y, message.angular.z = float(index), 0.1
        message.linear.x = float(time.monotonic_ns())
        if fast:
            failed += not channel.send(encode_twist(message))
        else:
            publisher.publish(message)
    time.sleep(1.5)
    return 5 if failed else 0


def receive(fast: bool, count: int, output: str) -> int:
    latency = [-1] * count
    done = False

    def received(linear) -> None:
        nonlocal done
        now = time.monotonic_ns()
        index = linear.y
        if 0 <= index < count:
            latency[int(index)] = now - int(linear.x)
        done = done or index == count - 1

    limit = time.monotonic() + float(os.environ.get('LIMIT_S', '300'))
    if fast:
        channel = Receiver('/cmd_vel', TWIST)
        while not done and time.monotonic() < limit:
            result = channel.receive(0.1, decode_twist)
            if result:
                received(result[0].linear)
    else:
        node = rclpy.create_node('pqcf_bench_recv')
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
        node.create_subscription(Twist, os.environ.get('RECV_TOPIC', '/cmd_vel/verified'),
                                 lambda m: received(m.linear), qos)
        while not done and time.monotonic() < limit:
            rclpy.spin_once(node, timeout_sec=0.2)
    print(f'receiver_cpu_s={time.process_time():.3f}', file=sys.stderr)
    with open(output, 'w', encoding='ascii') as handle:
        handle.writelines(f'{index} {value}\n' for index, value in enumerate(latency))
    return 0


if __name__ == '__main__':
    rclpy.init()
    if sys.argv[1] == 'send':
        raise SystemExit(send(sys.argv[2] == 'fast', float(sys.argv[3]), int(sys.argv[4])))
    raise SystemExit(receive(sys.argv[2] == 'fast', int(sys.argv[3]), sys.argv[4]))
