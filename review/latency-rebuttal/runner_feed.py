"""不經 signer / verifier：直接餵捏造的 VerificationEvent 給未修改的 latency_runner。測 LAT-02、03、04、05。"""
import csv, subprocess, sys, time
import rclpy
from geometry_msgs.msg import Twist
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import VerificationEvent
rclpy.init(); n = rclpy.create_node('feed'); q = QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE)
R = '/ros2_ws/install/ros2_pqc_bench/lib/ros2_pqc_bench/latency_runner'
def go(label, plan, N=40, delay=0.0):
    """plan(i) 傳回對 runner 第 i 筆的回應 sequence，None 表示遺失；delay 秒為真實延遲，age_ns 一律捏造為 12345。"""
    got, due = [], []
    p = n.create_publisher(VerificationEvent, '/pqc/verify_event', q)
    s = n.create_subscription(Twist, '/cmd_vel/raw', lambda m: (got.append(int(m.linear.x)), due.append((time.monotonic() + delay, int(m.linear.x)))), q)
    rclpy.spin_once(n, timeout_sec=.1)
    out = f'/tmp/feed_{label}.csv'; r = subprocess.Popen([R, '--ros-args', '-p', f'count:={N}', '-p', 'rate_hz:=20.0', '-p', f'output_csv:={out}'], stderr=subprocess.DEVNULL)
    end = time.monotonic() + 7
    while r.poll() is None and time.monotonic() < end:
        rclpy.spin_once(n, timeout_sec=.005)
        while due and due[0][0] <= time.monotonic():
            k = plan(due.pop(0)[1])
            if k is not None:
                e = VerificationEvent(); e.sequence = k; e.age_ns = 12345; e.ok = k != FAIL; e.result_code = 0 if e.ok else 4; p.publish(e)
    rc = r.poll()
    if rc is None: r.send_signal(2); r.wait()
    rows = list(csv.DictReader(open(out)))
    print(f"{label}: runner {'自行結束 rc=%d' % rc if rc is not None else '7 s 仍未結束（正常約 2 s）'}；feed 收到 {len(got)}/{N}；CSV {len(rows)} 筆；缺號 {sorted(set(range(N)) - {int(x['sequence']) for x in rows})}；e2e_ns 值 {sorted({x['e2e_ns'] for x in rows})}", flush=True)
    n.destroy_publisher(p); n.destroy_subscription(s); time.sleep(.3)
    return len(got)
FAIL = -1
def full(label, plan, **k):
    """對照必須由 feed 收滿 40 筆才有效；runner 不等配對就發佈，首筆可能漏接，漏接就重試。"""
    for a in range(8):
        if go(f'{label}_try{a}', plan, **k) == 40: return
    print(label, '沒有取得有效對照')
full('control_delay100ms', lambda i: i, delay=.1)
full('drop_middle', lambda i: None if i == 20 else i)
full('drop_first_shifted', lambda i: None if i == 0 else i - 1)   # signer 漏收第 0 筆後的實際編號方式
FAIL = 10; full('one_failed', lambda i: i)
