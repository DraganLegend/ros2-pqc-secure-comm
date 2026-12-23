"""獨立反駁 N-01。用法：probe.py KIND SIGNAL WAKE COUNT [SETTLE]，KIND 為 verifier|signer|plain。
WAKE：逾時未結束時用什麼喚醒：msg（送一筆訊息）、again（再送一次同樣訊號）、none（只再等 20 s）。
SETTLE：發現節點後，靜置幾秒才送訊號（預設 1.0，避開啟動期）。不使用原報告的 harness。"""
import os, signal, subprocess, sys, tempfile, time
import rclpy
from geometry_msgs.msg import Twist
from ros2_pqc_interfaces.msg import SignedTwist

KIND, SIG, WAKE, COUNT = sys.argv[1], getattr(signal, 'SIG' + sys.argv[2]), sys.argv[3], int(sys.argv[4])
SETTLE = float(sys.argv[5]) if len(sys.argv) > 5 else 1.0
K, I = '/tmp/keys', '/ros2_ws/install'
PLAIN = '''import rclpy
from geometry_msgs.msg import Twist
rclpy.init(); n = rclpy.create_node('plain'); n.create_subscription(Twist, '/cmd_vel/raw', lambda m: None, 10)
try: rclpy.spin(n)
except KeyboardInterrupt: pass
'''
CMD = {'plain': [sys.executable, '-c', PLAIN],
       'signer': [f'{I}/ros2_pqc_signer/lib/ros2_pqc_signer/signer_node', '--ros-args', '-p', f'private_key_path:={K}/signer/mldsa44_private.key'],
       'verifier': [f'{I}/ros2_pqc_verifier/lib/ros2_pqc_verifier/verifier_node', '--ros-args', '-p', f'trust_store_path:={K}/trust/trust_store.yaml']}[KIND]
T, topic = (SignedTwist, '/cmd_vel/signed') if KIND == 'verifier' else (Twist, '/cmd_vel/raw')
SHIM = {k: v for k, v in os.environ.items() if k.startswith('N01_')}
rclpy.init(); n = rclpy.create_node('probe'); pub = n.create_publisher(T, topic, 10)


def until(cond, sec):
    end = time.monotonic() + sec
    while not cond() and time.monotonic() < end: rclpy.spin_once(n, timeout_sec=.01)
    return cond()


def order(path, t0):
    """送出訊號後：誰先發生，以及 trigger 與 shutdown 之間主執行緒是否已重新進入 rcl_wait。"""
    ev = [(int(a), b, c) for a, b, c in (l.split() for l in open(path)) if int(a) >= t0]
    tr = next((t for t, th, e in ev if e == 'trigger' and th == 'other'), None)
    sb = next((t for t, th, e in ev if e == 'shutdown_begin' and th == 'other'), None)
    se = next((t for t, th, e in ev if e == 'shutdown_end' and th == 'other'), None)
    if None in (tr, sb, se): return 'order=?', ev[:8]
    re = [t for t, th, e in ev if e == 'wait_enter' and tr < t < se]
    return ('trigger<shutdown' if tr < sb else 'shutdown<trigger') + (',re-entered' if re else ''), \
        f'trigger→shutdown_end={(se - tr) / 1e3:.0f}us' + (f' trigger→wait_enter={(re[0] - tr) / 1e3:.0f}us' if re else '')


hang, woke, times, orders, codes = 0, 0, [], {}, {}
for i in range(COUNT):
    log = tempfile.mktemp(prefix='n01-')
    env = {**os.environ, **({'LD_PRELOAD': '/tmp/shim.so', 'N01_LOG': log} if SHIM else {})}
    p = subprocess.Popen(CMD, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    assert until(lambda: pub.get_subscription_count() == 1, 20), 'discovery'
    until(lambda: False, SETTLE)
    assert p.poll() is None, '節點提早結束'
    t0 = time.monotonic_ns(); p.send_signal(SIG)
    try: p.wait(5); times.append((time.monotonic_ns() - t0) / 1e9); stuck = False
    except subprocess.TimeoutExpired: stuck = True
    o = order(log, t0) if SHIM else None
    if o: orders[o[0], 'HANG' if stuck else 'exit'] = orders.get((o[0], 'HANG' if stuck else 'exit'), 0) + 1
    if stuck:
        hang += 1
        if WAKE == 'none': extra = 20
        else:
            extra = 5
            pub.publish(T()) if WAKE == 'msg' else p.send_signal(SIG)
        try: p.wait(extra); woke += 1
        except subprocess.TimeoutExpired: p.kill(); p.wait()
        if hang <= 3 and o: print('  hang', i, o, flush=True)
    codes[p.returncode] = codes.get(p.returncode, 0) + 1
    assert until(lambda: pub.get_subscription_count() == 0, 40), '舊節點未消失'
times.sort()
print(f'{KIND} SIG{sys.argv[2]} settle={SETTLE} {SHIM or "無 shim"}: n={COUNT} 5 s 未結束={hang}，{WAKE} 後結束={woke}/{hang}，'
      f'rc={codes}，其餘 p50={times[len(times) // 2] if times else 0:.3f} max={times[-1] if times else 0:.3f}s'
      + (f'，順序={orders}' if orders else ''), flush=True)
