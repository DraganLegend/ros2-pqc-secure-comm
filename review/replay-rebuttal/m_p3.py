"""獨立複查 P-3：無效高序號不得推高視窗。做法與對方 t2 不同，逐一確認之後仍可用更低/同序號合法訊息。"""
import rclpy
from reb_common import *
rclpy.init(); n = rclpy.create_node('t_p3')
ev = []
n.create_subscription(VerificationEvent, '/pqc/verify_event', ev.append, qos())
pub = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos())
v = verifier()
assert wait_until(n, lambda: pub.get_subscription_count() and n.count_publishers('/pqc/verify_event'), 15)
time.sleep(1)
r = Report()
def send(m):
    k = len(ev); pub.publish(m)
    assert wait_until(n, lambda: len(ev) > k, 5), 'no event'
    return NAMES[ev[-1].result_code]
def bad_digest(seq):
    m = signed(seq); m.payload_digest = [0] * 32; return m
BIG = 5_000_000
try:
    r.check('偽造簽章 高序號', send(signed(BIG, forge=True)), 'SIG_INVALID')
    r.check('錯 digest 更高序號', send(bad_digest(BIG + 1)), 'DIGEST_MISMATCH')
    r.check('過期 更高序號', send(signed(BIG + 2, ttl=50, age_s=5)), 'EXPIRED')
    r.check('未受信任 key 更高序號', send(signed(BIG + 3, key='nope')), 'KEY_NOT_TRUSTED')
    r.check('合法 低序號 1000 仍被接受（視窗未被推高）', send(signed(1000)), 'OK')
    r.check('先前偽造過的高序號改用合法簽章仍可被接受', send(signed(BIG)), 'OK')
finally:
    stop(v)
r.done()
