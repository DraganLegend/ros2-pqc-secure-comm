"""T4：跨 verifier 重放，以及不持有私鑰者繞過 replay 防護的兩條路徑。全程使用真實 signer 輸出。"""
import rclpy
from common import *
rclpy.init(); n = rclpy.create_node('t4')
ea, eb, oa, cap = [], [], [], []
n.create_subscription(VerificationEvent, '/pqc/verify_event', ea.append, qos())
n.create_subscription(VerificationEvent, '/robot_b/verify_event', eb.append, qos())
n.create_subscription(Twist, '/cmd_vel/verified', oa.append, qos())
n.create_subscription(SignedTwist, '/cmd_vel/signed', cap.append, qos())
raw = n.create_publisher(Twist, '/cmd_vel/raw', qos())
sa = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos())
sb = n.create_publisher(SignedTwist, '/robot_b/signed', qos())
direct = n.create_publisher(Twist, '/cmd_vel/verified', qos())
b = ['-r', '__node:=verifier_b', '-r', '/cmd_vel/signed:=/robot_b/signed', '-r', '/cmd_vel/verified:=/robot_b/verified',
     '-r', '/pqc/verify_event:=/robot_b/verify_event']
ps = [signer(), verifier(), verifier(*b)]
assert wait_until(n, lambda: raw.get_subscription_count() and sa.get_subscription_count() >= 2 and sb.get_subscription_count()
                  and n.count_publishers('/pqc/verify_event') and n.count_publishers('/robot_b/verify_event')
                  and n.count_publishers('/cmd_vel/signed') >= 2 and n.count_publishers('/cmd_vel/verified') >= 2)
time.sleep(1)
r = Report()
def nxt(lst, act):
    k = len(lst); act(); assert wait_until(n, lambda: len(lst) > k); return lst[k]
t = Twist(); t.linear.x = 0.7
try:
    e = nxt(ea, lambda: raw.publish(t)); wait_until(n, lambda: len(cap) >= 1)
    m = cap[0]
    r.check('robot A 接受 signer 的訊息', (NAMES[e.result_code], e.sequence), ('OK', 0))
    r.check('同一筆重放到 robot A', NAMES[nxt(ea, lambda: sa.publish(m)).result_code], 'REPLAY')
    r.check('同一筆重放到 robot B（topic 已 remap，topic_name 參數仍為預設）', NAMES[nxt(eb, lambda: sb.publish(m)).result_code], 'OK')
    time.sleep(0.7)
    r.check('TTL 後 SignedTwist 重放到 robot A', NAMES[nxt(ea, lambda: sa.publish(m)).result_code], 'EXPIRED')
    e = nxt(ea, lambda: raw.publish(m.command))
    r.check('把擷取到的 command 送進 /cmd_vel/raw，由 signer 重新簽', (NAMES[e.result_code], e.sequence), ('OK', 1))
    wait_until(n, lambda: False, 0.3); k, j = len(oa), len(ea)
    direct.publish(m.command); wait_until(n, lambda: len(oa) > k, 2)
    r.check('直接發佈 /cmd_vel/verified：訂閱者收到數, 驗證事件數', (len(oa) - k, len(ea) - j), (1, 0))
finally:
    stop(*ps)
r.done()
