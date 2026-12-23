"""獨立驗證 F-1：同一筆 signed 能否重放到另一個 verifier。
A=預設；B=remap 訊息 topic、同金鑰、topic_name 參數相同；C=topic_name 參數不同（F-1 所述的推翻條件）。"""
import rclpy
from reb_common import *
rclpy.init(); n = rclpy.create_node('t_f1')
ea, eb, ec, cap = [], [], [], []
n.create_subscription(VerificationEvent, '/pqc/verify_event', ea.append, qos())
n.create_subscription(VerificationEvent, '/rb/verify_event', eb.append, qos())
n.create_subscription(VerificationEvent, '/rc/verify_event', ec.append, qos())
n.create_subscription(SignedTwist, '/cmd_vel/signed', cap.append, qos())
raw = n.create_publisher(Twist, '/cmd_vel/raw', qos())
sa = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos())
sb = n.create_publisher(SignedTwist, '/rb/signed', qos())
sc = n.create_publisher(SignedTwist, '/rc/signed', qos())
B = ['-r', '__node:=vb', '-r', '/cmd_vel/signed:=/rb/signed', '-r', '/cmd_vel/verified:=/rb/verified', '-r', '/pqc/verify_event:=/rb/verify_event']
C = ['-r', '__node:=vc', '-p', 'topic_name:=/robot_c/raw', '-r', '/cmd_vel/signed:=/rc/signed', '-r', '/cmd_vel/verified:=/rc/verified', '-r', '/pqc/verify_event:=/rc/verify_event']
ps = [signer(), verifier(), verifier(*B), verifier(*C)]
assert wait_until(n, lambda: raw.get_subscription_count() and sa.get_subscription_count() >= 2
                  and sb.get_subscription_count() and sc.get_subscription_count()
                  and n.count_publishers('/rb/verify_event') and n.count_publishers('/rc/verify_event'), 15)
time.sleep(1.5)
r = Report()
def nxt(lst, act):
    k = len(lst); act()
    assert wait_until(n, lambda: len(lst) > k, 5), 'no event'
    return NAMES[lst[k].result_code]
try:
    t = Twist(); t.linear.x = 0.6
    r.check('A 接受原始訊息', nxt(ea, lambda: raw.publish(t)), 'OK')
    assert wait_until(n, lambda: len(cap) >= 1, 5); m = cap[0]
    r.check('同一筆重放回 A（同一行程，視窗記得）', nxt(ea, lambda: sa.publish(m)), 'REPLAY')
    r.check('同一筆重放到 B（別的 verifier 行程，同金鑰同 topic_name）', nxt(eb, lambda: sb.publish(m)), 'OK')
    r.check('同一筆送到 C（topic_name 參數不同）→ 推翻條件', nxt(ec, lambda: sc.publish(m)), 'DIGEST_MISMATCH')
finally:
    stop(*ps)
r.done()
