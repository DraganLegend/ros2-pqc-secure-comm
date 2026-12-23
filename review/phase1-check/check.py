"""彙整階段補測。用法：check.py <case>。節點皆為未修改的產品節點。
reorder_control / reorder_flood：攻擊者只訂閱與發佈 /cmd_vel/signed，不能扣留或延遲封包。
reorder_restart：同上，另加「verifier 在 stop 之後被 SIGKILL 並立即重啟」這個外部條件。
keys：per-robot 金鑰是否足以阻止跨機器人重放。"""
import os, subprocess, sys, threading, yaml
import rclpy
from rclpy.executors import SingleThreadedExecutor
from reb_common import *
from ros2_pqc_crypto.generate_demo_keys import generate_demo_keys

case = sys.argv[1]
N = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 20


def spin(n, t):
    end = time.time() + t
    while time.time() < end: rclpy.spin_once(n, timeout_sec=0.002)


def attacker(mode):
    """獨立程序。flood：平時持續送錯誤 digest 的訊息；看到 go 就停，看到 stop 後 30 ms 重放擷取的 go。"""
    rclpy.init(); n = rclpy.create_node('attacker')
    pub = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos(10))
    st = dict(go=None, fire=0.0, until=0.0, quiet=0.0)
    def on(m):
        if m.payload_digest[0] == 0 and m.payload_digest[1] == 0: return
        if m.command.linear.x > 0:
            if st['go'] is None or m.sequence > st['go'].sequence:
                st['go'], st['until'] = m, time.time() + 0.005
        elif st['go'] is not None and m.sequence == st['go'].sequence + 1:
            st['fire'] = time.time() + 0.03
    n.create_subscription(SignedTwist, '/cmd_vel/signed', on, qos())
    bogus = signed(5, forge=True); bogus.payload_digest = [0] * 32
    import rclpy.serialization as R
    bogus = R.serialize_message(bogus)
    while rclpy.ok():
        now = time.time()
        if st['fire'] and now >= st['fire']:
            pub.publish(st['go']); st['fire'] = 0.0; st['until'] = 0.0; st['quiet'] = now + 0.1
        if mode == 'flood' and now > st['quiet'] and (st['until'] == 0.0 or now < st['until']):
            for _ in range(20): pub.publish(bogus)
        try: rclpy.spin_once(n, timeout_sec=0.0005)
        except BaseException: break


if case == 'attacker': attacker(sys.argv[2] if len(sys.argv) > 2 else 'none'); raise SystemExit

rclpy.init(); n = rclpy.create_node('op')
out, ev, cap = [], [], []
n.create_subscription(Twist, '/cmd_vel/verified', lambda m: out.append((m.linear.x, m.linear.y)), qos())
n.create_subscription(VerificationEvent, '/pqc/verify_event', lambda m: ev.append((m.sequence, NAMES[m.result_code], m.age_ns / 1e6)), qos())

if case.startswith('reorder') and case != 'reorder_restart':
    raw = n.create_publisher(Twist, '/cmd_vel/raw', qos(10))
    ps = [signer(), verifier(), subprocess.Popen([sys.executable, __file__, 'attacker', case.split('_')[1]])]
    assert wait_until(n, lambda: raw.get_subscription_count() == 1 and n.count_publishers('/cmd_vel/signed') == 2
                      and n.count_publishers('/cmd_vel/verified') == 1, 15)
    spin(n, 1.5)
    r = {}
    for i in range(N):
        for x, w in ((1.0, 0.1), (0.0, 0.6)):
            t = Twist(); t.linear.x = x; t.linear.y = float(i); raw.publish(t); spin(n, w)
        got = tuple('go' if x else 'stop' for x, y in out if y == float(i))
        r[got] = r.get(got, 0) + 1
    print(f'{case} trials={N} 各輪 verified 順序: {r}')
    print(f'  最後一筆是舊 go 且 stop 已先執行: {sum(v for k, v in r.items() if k[-2:] == ("stop", "go"))}/{N}')
    stop(*ps)

if case == 'reorder_restart':
    raw = n.create_publisher(Twist, '/cmd_vel/raw', qos(10))
    sig = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos(10))
    n.create_subscription(SignedTwist, '/cmd_vel/signed', cap.append, qos(10))
    s = signer(); v = verifier(); hit = 0; rows = []
    assert wait_until(n, lambda: raw.get_subscription_count() == 1, 15); spin(n, 1.5)
    for i in range(N):
        # 被 SIGKILL 的行程在 discovery 中會殘留，所以用探測命令確認新 verifier 已可驗證並執行
        out.clear(); end = time.time() + 15
        while not out and time.time() < end:
            t = Twist(); t.linear.y = -1.0; raw.publish(t); spin(n, 0.1)
        assert out, 'verifier 未就緒'
        spin(n, 0.5); cap.clear(); out.clear(); ev.clear()
        for x in (1.0, 0.0):
            t = Twist(); t.linear.x = x; t.linear.y = float(i); raw.publish(t); spin(n, 0.03)
        go = next(m for m in cap if m.command.linear.x > 0)
        before = [x for x, y in out]
        v.kill(); v.wait(); v = verifier()
        end = time.time() + 1.0
        while time.time() < end: sig.publish(go); spin(n, 0.005)
        got = [x for x, y in out]
        ok = before == [1.0, 0.0] and got == [1.0, 0.0, 1.0]; hit += ok
        rows.append((got, [round(a) for _, c, a in ev if c == 'OK'][2:]))
    print(f'{case} trials={N}（TTL 500 ms，UDP）go、stop 都已執行，重啟後舊 go 再次執行: {hit}/{N}')
    for r in rows: print('  verified linear.x 順序, 重放被接受時的 age(ms):', r)
    stop(s, v)

if case == 'keys':
    d = '/tmp/pr'
    for r in 'ab': generate_demo_keys(keys_dir=f'{d}/{r}', source_id=f'robot_{r}', key_id=f'k_{r}', overwrite=True)
    e = {r: yaml.safe_load(open(f'{d}/{r}/trust/trust_store.yaml'))['trusted_keys'][0] for r in 'ab'}
    for r in 'ab': e[r]['public_key_path'] = f'{d}/{r}/trust/demo_source_mldsa44_pub.key'
    yaml.safe_dump({'trusted_keys': [e['a'], e['b']]}, open(f'{d}/shared.yaml', 'w'))
    yaml.safe_dump({'trusted_keys': [e['b']]}, open(f'{d}/only_b.yaml', 'w'))
    pub = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos(10)); seq = 0
    for label, store, topic in (('兩把金鑰都在 robot_b 的 trust store', 'shared', '/cmd_vel/raw'),
                                ('robot_b 的 trust store 只有自己的金鑰', 'only_b', '/cmd_vel/raw'),
                                ('兩把都在，但 robot_b 用自己的 topic_name', 'shared', '/robot_b/cmd_vel/raw')):
        p = start('ros2_pqc_verifier', 'verifier_node', '-p', f'trust_store_path:={d}/{store}.yaml', '-p', f'topic_name:={topic}')
        assert wait_until(n, lambda: pub.get_subscription_count() == 1 and n.count_publishers('/pqc/verify_event') == 1, 15); spin(n, 1)
        got = []
        for r, tp in (('a', '/cmd_vel/raw'), ('b', topic)):
            ev.clear(); out.clear(); seq += 1
            pub.publish(signed(seq, 1.0, f'robot_{r}', f'k_{r}', tp, 500, keyfile=f'{d}/{r}/signer/mldsa44_private.key'))
            wait_until(n, lambda: ev, 5); spin(n, 0.3)
            got.append(f'robot_{r} 簽的命令 -> {ev[0][1] if ev else None}, verified={len(out)}')
        print(f'{label}: ' + '；'.join(got)); stop(p); wait_until(n, lambda: pub.get_subscription_count() == 0, 10)
