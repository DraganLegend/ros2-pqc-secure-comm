"""T5：操作者經真實 signer 送 go，100 ms 後送 stop；看機器人端最後收到的是哪一個。"""
import subprocess, sys
import rclpy
from common import *
N = 25
rclpy.init(); n = rclpy.create_node('operator')
out = []
n.create_subscription(Twist, '/cmd_vel/verified', out.append, qos())
raw = n.create_publisher(Twist, '/cmd_vel/raw', qos())
def run(mode, window):
    ps = [signer(), verifier(window=window)]
    if mode != 'none': ps.append(subprocess.Popen([sys.executable, '/src/review/replay/attacker.py', mode]))
    assert wait_until(n, lambda: raw.get_subscription_count() == 1 and n.count_publishers('/cmd_vel/verified') == 1
                      and n.count_publishers('/cmd_vel/signed') == (1 if mode == 'none' else 2))
    wait_until(n, lambda: False, 1.5)
    res = dict(inverted=0, stop_last=0, stop_lost_go_last=0, none=0)
    for i in range(N):
        for x, w in ((1.0, 0.1), (0.0, 0.25)):
            t = Twist(); t.linear.x = x; t.linear.y = float(i); raw.publish(t); wait_until(n, lambda: False, w)
        got = [t.linear.x for t in out if t.linear.y == i]; 
        if got[-2:] == [0.0, 1.0]: res['inverted'] += 1
        elif got[-1:] == [0.0]: res['stop_last'] += 1
        elif got[-1:] == [1.0]: res['stop_lost_go_last'] += 1
        else: res['none'] += 1
    stop(*ps); out.clear(); time.sleep(0.5)
    print(f'RESULT | attacker={mode:8s} replay_window_size={window:2d} trials={N} {res}', flush=True)
for a in (('none', 64), ('noflood', 64), ('flood', 64), ('flood', 1)): run(*a)
