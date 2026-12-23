"""反駁 F-2 端到端：能否讓機器人最後收到舊 go。
A=威脅模型內的攻擊者(只訂閱/發佈, 重放已擷取的 go)；B=可延遲/重排的 MITM(夾在 signer 與 verifier 之間)。
operator 經真實 signer 送 go(x=1) 再 100ms 送 stop(x=0)。看 /cmd_vel/verified 每輪最後一筆。"""
import subprocess, sys, time
import rclpy
from reb_common import *

MODE = sys.argv[1]      # replay | mitm
N = 20
rclpy.init(); n = rclpy.create_node('op_f2')
out = []
n.create_subscription(Twist, '/cmd_vel/verified', lambda m: out.append((time.time(), m.linear.x, m.linear.y)), qos())
raw = n.create_publisher(Twist, '/cmd_vel/raw', qos())

if MODE == 'mitm':
    # verifier 只收 shim 轉發的訊息；shim 會把 go 延到 stop 之後
    vb = ['-r', '/cmd_vel/signed:=/mitm/signed']
    ps = [signer(), verifier(*vb), subprocess.Popen([sys.executable, '/src/review/replay-rebuttal/m_shim.py'])]
    need_pubs = 2    # signer + shim 都發到某處；verifier 訂閱 /mitm/signed
else:
    ps = [signer(), verifier(), subprocess.Popen([sys.executable, '/src/review/replay-rebuttal/m_replay.py'])]
    need_pubs = 2
assert wait_until(n, lambda: raw.get_subscription_count() >= 1 and n.count_publishers('/cmd_vel/verified') == 1, 15)
wait_until(n, lambda: False, 2.0)

res = {'inverted(最後是go)': 0, 'stop_last(最後是stop)': 0, 'only_stop': 0, 'only_go': 0, 'none': 0}
for i in range(N):
    for x, w in ((1.0, 0.1), (0.0, 0.0)):
        t = Twist(); t.linear.x = x; t.linear.y = float(i); raw.publish(t)
        end = time.time() + w
        while time.time() < end: rclpy.spin_once(n, timeout_sec=0.005)
    end = time.time() + 1.5
    while time.time() < end: rclpy.spin_once(n, timeout_sec=0.005)
    got = [x for _, x, y in out if y == float(i)]
    if got[-2:] == [0.0, 1.0]: res['inverted(最後是go)'] += 1
    elif 1.0 in got and got[-1] == 0.0: res['stop_last(最後是stop)'] += 1
    elif got == [0.0]: res['only_stop'] += 1
    elif got == [1.0]: res['only_go'] += 1
    else: res['none'] += 1
    out.clear()
print(f'MODE={MODE} trials={N} {res}')
stop(*ps); print('exit=0')
