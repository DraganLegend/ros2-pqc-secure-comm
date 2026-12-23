"""查核用對照：每個反例都配一個只差一個條件的對照。用法：probe.py {logic|live}。匯入對方的測試架，但不修改它。"""
import sys, time
sys.path.insert(0, '/src/review/phase2-fuzz')
from collections import Counter
import cdr, spec
from harness import Bench, to_ros
from ops import T0, Op, build
from spec import NAMES, replace


def logic():
    b = Bench()
    def go(m, now=T0):
        b.reset(); e, v = b.feed(to_ros(m), now); return NAMES[e.result_code], e.age_ns, v == [m.cmd]
    m = build(Op(cmd=(0x3FF0000000000000,) + (0,) * 5), b.keys, T0, [])
    print('P1-32 時間欄位（now = stamp）')
    print('  原訊息                      ', go(m))
    for k in (1, 2, 3):
        x = replace(m, sec=m.sec - k, nsec=m.nsec + k * 10**9)
        print(f'  sec-{k}, nanosec+{k}e9（總和同）', go(x), 'nanosec =', x.nsec)
    print('  對照：只改 sec-1            ', go(replace(m, sec=m.sec - 1)))
    print('  對照：sec-1, nanosec+1e9+1  ', go(replace(m, sec=m.sec - 1, nsec=m.nsec + 10**9 + 1)))
    print('P1-03 age_ns（ttl 500 ms）')
    for ahead in (-1, 0, 1, 10**9, 3600 * 10**9):
        print(f'  stamp = now {ahead:+d} ns', go(build(Op(age=-ahead), b.keys, T0, [])))


def live():
    import rclpy
    from ros2_pqc_interfaces.msg import SignedTwist
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from rclpy.serialization import deserialize_message
    from live import Live
    import wire
    rclpy.init(); l = Live()
    q = QoSProfile(depth=200, reliability=ReliabilityPolicy.RELIABLE)
    raws, typed = [], []           # 同一 topic 的第二、三個訂閱者：確認封包真的送達，以及型別化讀取會不會遺失
    l.create_subscription(SignedTwist, '/cmd_vel/signed', raws.append, q, raw=True)
    l.create_subscription(SignedTwist, '/cmd_vel/signed', typed.append, q)
    l.until(lambda: l.pub.get_subscription_count() == 3, 10)
    for _ in range(100):           # 等三個訂閱者都收得到
        raws.clear(), typed.clear(); l.batch([])
        if raws and typed: break
    def go(raw):
        raws.clear(), typed.clear()
        ev, ver = l.batch([raw] if raw is not None else [])
        mine = lambda: [t for t in typed if t.sequence == seq[0]]   # 序號只有本筆使用，排除哨兵
        l.until(lambda: any(bytes(r)[:len(raw or b'x')] == raw for r in raws) and (mine() or raw is None or len(raw) < 1000), 2 if raw else .1)
        got = [r for r in raws if raw is not None and bytes(r)[:len(raw)] == raw]
        try: dec = raw is not None and bool(deserialize_message(raw, SignedTwist))
        except Exception as e: dec = type(e).__name__
        return dict(原始訂閱者收到=len(got), 型別化訂閱者收到=len(mine()), 可解碼=dec,
                    event=[NAMES[e.result_code] for e in ev], verified=len(ver))
    seq = [2000]
    def base():
        seq[0] += 1
        return wire.base(l.keys, time.time_ns(), seq=seq[0])
    cases = {
        'P1-34 對方的反例：截成 200 bytes': lambda: wire.apply(wire.TEMPLATE[:200], base()),
        '  對照：同一訊息完整長度': lambda: cdr.encode(vars(base())),
        '  對照：什麼都不送': lambda: None,
    }
    for n in ('schema', 'source', 'key'):
        def f(suffix, n=n):
            m = base(); return cdr.encode({**vars(m), n: getattr(m, n).encode() + suffix})
        cases[f'P1-32 {n} 附加 \\0evil'] = lambda f=f: f(b'\0evil')
        cases[f'  對照：{n} 附加 evil（無 NUL）'] = lambda f=f: f(b'evil')
    for name, make in cases.items():
        c = Counter(str(go(make())) for _ in range(20))
        for k, v in c.items(): print(f'{name}: {v}/20 {k}')
    print('verifier 仍在執行:', l.proc.poll() is None)
    print('verifier log:', Counter(x for x in open(l.logfile.name, errors='replace').read().splitlines() if '_handler is disabled' not in x and 'faulthandler' not in x).most_common(5))
    l.stop()


{'logic': logic, 'live': live}[sys.argv[1]]()
