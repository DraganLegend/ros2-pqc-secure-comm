"""T6 送出單一畸形封包後，verifier 是否還能處理後續的合法訊息。每個案例都用全新的 verifier。"""
import sys
from common import *
rclpy.init()
CASES = {
    'control': lambda: cdr(signed_fields(seq=1)),
    'empty': lambda: b'',
    'header_only': lambda: b'\0\1\0\0',
    'bad_encapsulation': lambda: b'\xff\xff\0\0' + bytes(64),
    'be_header_le_body': lambda: b'\0\0\0\0' + cdr(signed_fields(seq=1))[4:],
    'schema_len_7fffffff': lambda: None,
}
for name in sys.argv[1:] or CASES:
    rig = Rig(log=f'/tmp/t6_{name}.log')
    if name.startswith('schema_len'):
        off = {}; raw = bytearray(cdr(signed_fields(seq=1), off)); raw[off['schema']:off['schema'] + 4] = b'\xff\xff\xff\x7f'; raw = bytes(raw)
    else:
        raw = CASES[name]()
    ev, _ = rig.send(raw, timeout=1)
    res = []
    for s in range(2, 8):
        e, tw = rig.send(cdr(signed_fields(seq=s)), timeout=2)
        res.append(CODES[e.result_code] if e else 'NO EVENT')
    print(f'{name}: 封包本身 {show(ev)}; 之後 6 筆合法訊息 {res}; alive={rig.alive()} subs={rig.pub.get_subscription_count()}')
    # 換一個全新的 publisher，區分是 verifier 端還是測試端 writer 卡住
    q = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
    p2 = rig.create_publisher(SignedTwist, '/cmd_vel/signed', q)
    rig.until(lambda: p2.get_subscription_count() == 1, 5); rig.spin(.5)
    rig.events.clear(); p2.publish(cdr(signed_fields(seq=20))); rig.until(lambda: rig.events, 2)
    print(f'{name}: 改用新的 publisher 後 {show(rig.events[0] if rig.events else None)}')
    rig.stop(); rig.destroy_node()
