#!/usr/bin/env python3
"""同一台機器人上有 N 個程式元件發布同一個 /cmd_vel（Nav2 有 6 個），量有多少命令真的送到。

  two_publishers.py recv SECONDS            印出每個發布者送達的筆數與最長中斷
  two_publishers.py send N ACTIVE SECONDS   建立 N 個發布者，只有前 ACTIVE 個以 20 Hz 送出，其他閒置（如 Nav2 的 recovery 行為）
"""
import json
import sys
import time

import rclpy
from geometry_msgs.msg import Twist

rclpy.init()
node = rclpy.create_node('compat_' + sys.argv[1])
if sys.argv[1] == 'recv':
    times = {}

    def got(m):
        times.setdefault(int(m.linear.x), []).append((time.monotonic(), int(m.angular.z)))

    node.create_subscription(Twist, '/cmd_vel', got, 100)
    end = time.monotonic() + float(sys.argv[2])
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=0.1)
    print('RECV ' + json.dumps({k: {'received': len(v), 'highest': max(n for _, n in v),
                                    'longest_gap_s': round(max([b[0] - a[0] for a, b in zip(v, v[1:])] or [0]), 2)}
                                for k, v in sorted(times.items())}), flush=True)
else:
    count, active, seconds = int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])
    publishers = [node.create_publisher(Twist, '/cmd_vel', 10) for _ in range(count)]
    end = time.monotonic() + 5  # discovery and handshakes
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=0.05)
    n, start = 0, time.monotonic()
    while time.monotonic() - start < seconds:
        n += 1
        for i in range(active):
            m = Twist()
            m.linear.x, m.angular.z = float(i), float(n)
            publishers[i].publish(m)
        time.sleep(max(0, start + n * 0.05 - time.monotonic()))
    print('SENT ' + json.dumps({'each': n, 'publishers': count, 'active': active}), flush=True)
    time.sleep(1)
