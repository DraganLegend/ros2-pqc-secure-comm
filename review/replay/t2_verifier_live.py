"""T2：對真實 verifier_node 發送 SignedTwist，觀察 VerificationEvent 與 /cmd_vel/verified。"""
import copy
import rclpy
from common import *
rclpy.init(); n = rclpy.create_node('t2')
ev, out = [], []
n.create_subscription(VerificationEvent, '/pqc/verify_event', ev.append, qos())
n.create_subscription(Twist, '/cmd_vel/verified', out.append, qos())
pub = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos())
v = verifier()
assert wait_until(n, lambda: pub.get_subscription_count() and n.count_publishers('/pqc/verify_event') and n.count_publishers('/cmd_vel/verified'))
time.sleep(1)
r = Report()
def send(m):
    k = len(ev); pub.publish(m)
    assert wait_until(n, lambda: len(ev) > k), 'no event'
    return NAMES[ev[-1].result_code]
def redigest(m): m.payload_digest = list(digest(m)); return m
try:
    print('--- A 狀態更新是否晚於驗章／TTL：先送高序號的無效訊息，再送低序號合法訊息')
    r.check('偽造簽章 seq=2^64-1', send(signed(U64, forge=True)), 'SIG_INVALID')
    m = signed(U64); m.payload_digest = [0] * 32
    r.check('錯誤 digest seq=2^64-1', send(m), 'DIGEST_MISMATCH')
    r.check('未受信任 key seq=2^64-1', send(signed(U64, key='nope')), 'KEY_NOT_TRUSTED')
    r.check('合法簽章但已過期 seq=2^64-1', send(signed(U64, ttl=100, age_s=5)), 'EXPIRED')
    m0 = signed(0)
    r.check('合法 seq=0 仍被接受（視窗未被推高）', send(m0), 'OK')
    print('--- B 重複與竄改')
    r.check('原封重送 seq=0', send(m0), 'REPLAY')
    m = copy.deepcopy(m0); m.header.stamp.sec = 1; m.header.frame_id = 'x'
    r.check('只改未簽章的 header 再重送', send(m), 'REPLAY')
    m = copy.deepcopy(m0); m.sequence = 1
    r.check('改 sequence', send(m), 'DIGEST_MISMATCH')
    r.check('改 sequence 並重算 digest', send(redigest(m)), 'SIG_INVALID')
    m = copy.deepcopy(m0); m.key_id = 'alias_key'
    r.check('換成同公鑰的另一 key_id 並重算 digest', send(redigest(m)), 'SIG_INVALID')
    m = copy.deepcopy(m0); m.source_id = 'source_b'
    r.check('換成同公鑰的另一 source_id 並重算 digest', send(redigest(m)), 'SIG_INVALID')
    r.check('為其他 topic 簽的訊息', send(signed(1, topic='/arm/raw')), 'DIGEST_MISMATCH')
    m = signed(1, topic='/arm/raw')
    r.check('同上並重算 digest', send(redigest(m)), 'SIG_INVALID')
    m = signed(1); m.source_stamp.sec = -1
    r.check('負的 source_stamp', send(m), 'INTERNAL_ERROR')
    r.check('上述失敗都未消耗 seq=1', send(signed(1)), 'OK')
    print('--- C 視窗內亂序：go(100) 晚於 stop(163) 到達')
    k = len(out)
    go = signed(100, x=1.0)
    r.check('stop seq=163', send(signed(163, x=0.0)), 'OK')
    r.check('go seq=100（落後 63）', send(go), 'OK')
    wait_until(n, lambda: len(out) >= k + 2, 2)
    r.check('/cmd_vel/verified 的 linear.x 順序', [t.linear.x for t in out[k:]], [0.0, 1.0])
    r.check('seq=99（落後 64）', send(signed(99)), 'REPLAY')
    print('--- D 跳號與過期重放的事件')
    r.check('跳號 163 -> 1000000', send(signed(1000000)), 'OK')
    r.check('  事件 reason 是否提到缺口', ev[-1].reason, '')
    r.check('跳號後遲到的 164', send(signed(164)), 'REPLAY')
    m = signed(1000001, ttl=300)
    r.check('短 TTL seq=1000001', send(m), 'OK')
    time.sleep(0.5)
    r.check('同一筆在 TTL 後重放', send(m), 'EXPIRED')
    print('--- E 合法簽章的極大序號（source_b，與 demo_source 隔離）')
    r.check('source_b seq=0', send(signed(0, source='source_b')), 'OK')
    r.check('source_b seq=2^64-1', send(signed(U64, source='source_b')), 'OK')
    r.check('source_b 後續 1,2,3', [send(signed(q, source='source_b')) for q in (1, 2, 3)], ['REPLAY'] * 3)
    r.check('demo_source 不受影響', send(signed(1000002)), 'OK')
finally:
    stop(v)
r.done()
