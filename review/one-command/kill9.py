#!/usr/bin/env python3
"""訂閱者被 kill -9 後，重新啟動的訂閱者要多久才收到訊息。先 source 工作區。用法：kill9.py [輪數]"""
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 15
LIMIT = 10
PUB = '''
import rclpy
from std_msgs.msg import String
rclpy.init(); n = rclpy.create_node('pub'); p = n.create_publisher(String, 'chat', 10)
n.create_timer(0.02, lambda: p.publish(String(data='x' * 200))); rclpy.spin(n)
'''
SUB = '''
import rclpy
from std_msgs.msg import String
rclpy.init(); n = rclpy.create_node('sub')
n.create_subscription(String, 'chat', lambda m: print('got', flush=True), 10); rclpy.spin(n)
'''
clean = {k: v for k, v in os.environ.items() if not k.startswith(('ROS_SECURITY', 'ROS2_PQC', 'RMW_', 'FASTRTPS'))}


def rounds(name, env):
    pub, times, lost = subprocess.Popen([sys.executable, '-c', PUB], env=env, stderr=subprocess.DEVNULL), [], 0
    for _ in range(ROUNDS):
        start = time.monotonic()
        sub = subprocess.Popen([sys.executable, '-c', SUB], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        os.set_blocking(sub.stdout.fileno(), False)
        while not (sub.stdout.read() or b'') and time.monotonic() - start < LIMIT:
            time.sleep(0.02)
        elapsed = time.monotonic() - start
        times.append(elapsed)
        lost += elapsed >= LIMIT
        time.sleep(0.3)
        sub.send_signal(signal.SIGKILL)
        sub.wait()
    pub.kill()
    pub.wait()
    print(f'{name}: {ROUNDS} 輪，{lost} 輪在 {LIMIT} 秒內沒收到，最長 {max(times):.2f} 秒', flush=True)


with tempfile.TemporaryDirectory() as root:
    subprocess.run(['pqc_fleet', '--dir', root, 'secure', '--name', 'robot_1', '--domain', '41'], env=clean, check=True, capture_output=True)
    secured = {**clean, **dict(re.findall(r'^export (\w+)="(.*)"$', (Path(root) / 'current/env').read_text(), re.M))}
    rounds('工具設定（ROS_LOCALHOST_ONLY=1）', secured)
    rounds('工具設定，但 ROS_LOCALHOST_ONLY=0', {**secured, 'ROS_LOCALHOST_ONLY': '0'})
    rounds('沒有保護（ROS_LOCALHOST_ONLY=1）', {**clean, 'ROS_LOCALHOST_ONLY': '1', 'ROS_DOMAIN_ID': '42'})
