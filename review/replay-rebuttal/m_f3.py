"""反駁 F-3：區分「驗章 CPU 排擠」與「QoS 佇列／頻寬／測試寫法」。
三種灌送對照：昂貴(digest對、簽章錯，強迫驗章) / 便宜(digest錯，驗章前就擋) / 無。
關鍵：合法命令是「真正遺失(drop)」還是「被延遲到測試視窗外」。因此送完後再等 5s 長尾，統計曾經送達數與延遲。"""
import subprocess, sys, time, statistics
import rclpy
from reb_common import *

MODE = sys.argv[1]          # expensive | cheap | none
RATE_HZ = float(sys.argv[2]) if len(sys.argv) > 2 else 10.0
N = 30

rclpy.init(); n = rclpy.create_node('op_f3')
ev, out = [], []
n.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: ev.append((time.time(), m.sequence, m.result_code)), qos())
n.create_subscription(Twist, '/cmd_vel/verified', lambda m: out.append((time.time(), m.linear.x, m.linear.y)), qos())
raw = n.create_publisher(Twist, '/cmd_vel/raw', qos())
ps = [signer(), verifier()]
atk = None
if MODE != 'none':
    atk = subprocess.Popen([sys.executable, '/src/review/replay-rebuttal/m_flood.py', MODE])
    ps.append(atk)
assert wait_until(n, lambda: raw.get_subscription_count() == 1
                  and n.count_publishers('/cmd_vel/verified') == 1
                  and n.count_publishers('/cmd_vel/signed') == (1 if MODE == 'none' else 2), 15)
wait_until(n, lambda: False, 2)

sent = []
t0 = time.time()
nxt = time.time()
for i in range(N):
    for x in (1.0, 0.0):
        t = Twist(); t.linear.x = x; t.linear.y = float(i)
        raw.publish(t); sent.append((time.time(), x, float(i)))
        nxt += 1.0 / RATE_HZ
        end = nxt
        while time.time() < end:
            rclpy.spin_once(n, timeout_sec=0.002)
# 長尾：送完後再收 5 秒，看延遲到達的
tail = time.time() + 5
while time.time() < tail:
    rclpy.spin_once(n, timeout_sec=0.01)

delivered = {(round(x, 1), y) for _, x, y in out}
want = {(round(x, 1), y) for _, x, y in sent}
lat = []
for ts, x, y in sent:
    hits = [o for o, ox, oy in out if (round(ox, 1), oy) == (round(x, 1), y) and o >= ts]
    if hits: lat.append(hits[0] - ts)
flood_evts = [e for e in ev if e[1] == 5 or e[2] == 4]        # 攻擊者的 SIG_INVALID
bogus_seen = sum(1 for e in ev if e[2] == 4)
p = lambda v, q: sorted(v)[min(len(v) - 1, int(len(v) * q))] if v else float('nan')
print(f'MODE={MODE} rate={RATE_HZ}Hz sent={len(sent)} 曾送達={len(want & delivered)}/{len(want)} '
      f'真正未達={len(want - delivered)} bogus被驗章(SIG_INVALID事件)={bogus_seen}')
if lat:
    print(f'  合法命令送達延遲 ms: p50={p(lat,.5)*1e3:.1f} p95={p(lat,.95)*1e3:.1f} max={max(lat)*1e3:.1f}')
print(f'  verify 事件總數={len(ev)} 其中OK={sum(1 for e in ev if e[2]==0)} SIG_INVALID={bogus_seen}')
stop(*ps); print('exit=0')
