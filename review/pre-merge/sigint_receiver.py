# 與 docs/fast_channel_zh.md 的 Python 範例相同的接收迴圈，另外計數。argv: 設定 模式(none|rclpy)
import sys, time
from ros2_pqc_fast import TWIST, Receiver, decode_twist
if sys.argv[2] == 'rclpy':
    import rclpy
    rclpy.init()
receiver = Receiver('/cmd_vel', TWIST, sys.argv[1]); print('ready', flush=True)
count = 0
try:
    while True:
        if receiver.receive(0.1, decode_twist): count += 1
except KeyboardInterrupt:
    print('KeyboardInterrupt', count, flush=True)
