#!/usr/bin/env python3
"""獨立量測探針：包住未修改的 SignerNode / VerifierNode，逐訊息記錄各階段時間。

用法（容器內，已 source install/setup.bash）：
  probe.py signer|verifier|runner <輸出.json>
條件由環境變數控制：
  P_COUNT P_RATE           訊息數與頻率
  P_START=product          runner 與產品相同，啟動後不等待 discovery 就發佈
          matched          等 graph 上四個 topic 的 pub/sub 都出現，再靜置 2 s；首筆仍是冷的 callback 與簽章
          warm             同 matched，另先送暖機訊息並丟棄
  P_NOCRYPTO=1             sign/verify 換成固定值，其餘路徑不變
  P_PRECRYPTO=1            spin 前先做 50 次 sign 或 verify，去除首次密碼運算成本
  P_BLOCK_VERIFIER_MS=n    在 verifier 第一則訊息的 callback 內睡 n ms（故障注入）
  P_BLOCK_SPIN_MS=n        verifier 建好 subscription 之後、spin 之前睡 n ms（故障注入）
  P_KEYS                   金鑰目錄

時鐘：mono = perf_counter_ns（Linux CLOCK_MONOTONIC，同一主機跨行程可比）。
DDS 的 source/received timestamp 是 CLOCK_REALTIME，以各行程記錄的偏移換算成 mono。
"""
import json
import os
import signal
import sys
import time

T_PROC = time.perf_counter_ns()

import rclpy
import rclpy.executors
from rclpy.node import Node
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy

T_IMPORT = time.perf_counter_ns()
mono = time.perf_counter_ns
ROLE, OUT = sys.argv[1:3]
KEYS = os.environ.get('P_KEYS', '/ros2_ws/src/keys')


def env_int(name, default=0):
    return int(os.environ.get(name, default))


def offset():
    """realtime - mono，取 5 次中夾擠最緊的一次。"""
    best = None
    for _ in range(5):
        a = mono(); r = time.time_ns(); b = mono()
        if best is None or b - a < best[0]:
            best = (b - a, r - (a + b) // 2)
    return best[1]


REC = {'role': ROLE, 't_proc': T_PROC, 't_import': T_IMPORT, 'off0': offset(), 'msgs': []}
last_take = {}


def patched_take(self, sub):
    with sub.handle:
        info = sub.handle.take_message(sub.msg_type, sub.raw)
    if info is None:
        return None
    last_take.update(src=info[1]['source_timestamp'], rcv=info[1]['received_timestamp'], take=mono())
    return info[0]


rclpy.executors.Executor._take_subscription = patched_take


def dump():
    REC['off1'] = offset()
    with open(OUT, 'w') as handle:
        json.dump(REC, handle)


def wrap_publish(pub, cur, prefix):
    original = pub.publish

    def publish(msg):
        cur[prefix + '_matched'] = pub.get_subscription_count()
        cur[prefix + '0'] = mono()
        original(msg)
        cur[prefix + '1'] = mono()
    pub.publish = publish


def run_node(cls, args):
    rclpy.init(args=['x', '--ros-args'] + args)
    REC['t_init'] = mono()
    node = cls()
    REC['t_node'] = mono()
    return node


def make_signer():
    from ros2_pqc_signer.signer_node import SignerNode

    class Probe(SignerNode):
        def _on_raw_twist(self, msg):
            cur = self.cur
            cur.clear()
            cur.update(last_take, cb0=mono(), idx=int(msg.linear.x), seq=self._sequence)
            super()._on_raw_twist(msg)
            cur['cb1'] = mono()
            REC['msgs'].append(dict(cur))

    Probe.cur = {}
    node = run_node(Probe, ['-p', f'private_key_path:={KEYS}/signer/mldsa44_private.key'])
    real = node._backend.sign

    def sign(key, data):
        node.cur['op0'] = mono()
        out = b'\0' * 2420 if env_int('P_NOCRYPTO') else real(key, data)
        node.cur['op1'] = mono()
        return out
    node._backend.sign = sign
    wrap_publish(node._publisher, node.cur, 'pub')
    if env_int('P_PRECRYPTO'):
        for _ in range(50):
            real(node._private_key, b'\0' * 32)
    return node


def make_verifier():
    from ros2_pqc_verifier.verifier_node import VerifierNode

    class Probe(VerifierNode):
        def _on_signed_twist(self, msg):
            cur = self.cur
            cur.clear()
            cur.update(last_take, cb0=mono(), idx=int(msg.command.linear.x), seq=int(msg.sequence))
            if not REC['msgs'] and env_int('P_BLOCK_VERIFIER_MS'):
                time.sleep(env_int('P_BLOCK_VERIFIER_MS') / 1e3)
            super()._on_signed_twist(msg)
            cur['cb1'] = mono()
            REC['msgs'].append(dict(cur))

    Probe.cur = {}
    node = run_node(Probe, ['-p', f'trust_store_path:={KEYS}/trust/trust_store.yaml'])
    real = node._backend.verify

    def verify(key, data, sig):
        node.cur['op0'] = mono()
        out = True if env_int('P_NOCRYPTO') else real(key, data, sig)
        node.cur['op1'] = mono()
        return out
    node._backend.verify = verify
    wrap_publish(node._verified_publisher, node.cur, 'pub')
    original = node._event_publisher.publish

    def publish_event(event):
        node.cur.update(age_ns=int(event.age_ns), verify_ns=int(event.verify_ns), code=int(event.result_code),
                        ev_matched=node._event_publisher.get_subscription_count(), ev0=mono())
        original(event)
    node._event_publisher.publish = publish_event
    if env_int('P_PRECRYPTO'):
        key = node._trust_store.get_public_key(source_id='demo_source', key_id='demo_mldsa44_key_1', sig_scheme=1)
        for _ in range(50):
            real(key, b'\0' * 32, b'\0' * 2420)
    if env_int('P_BLOCK_SPIN_MS'):
        time.sleep(env_int('P_BLOCK_SPIN_MS') / 1e3)
    return node


def runner():
    from geometry_msgs.msg import Twist
    from ros2_pqc_interfaces.msg import VerificationEvent
    count, rate, start = env_int('P_COUNT', 40), float(os.environ.get('P_RATE', 20)), os.environ.get('P_START', 'product')
    qos = QoSProfile(reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST, depth=100)
    rclpy.init()
    REC['t_init'] = mono()
    node = Node('probe_runner')
    pub = node.create_publisher(Twist, '/cmd_vel/raw', qos)
    REC.update(sent={}, verified={}, events={})
    node.create_subscription(VerificationEvent, '/pqc/verify_event',
                             lambda m: REC['events'].__setitem__(int(m.sequence), mono()), qos)
    node.create_subscription(Twist, '/cmd_vel/verified',
                             lambda m: REC['verified'].__setitem__(int(m.linear.x), mono()), qos)
    REC['t_node'] = mono()

    def send(idx):
        msg = Twist()
        msg.linear.x = float(idx)
        msg.angular.z = 0.1
        REC['sent'][idx] = [mono(), pub.get_subscription_count()]
        pub.publish(msg)

    def spin_for(seconds):
        end = mono() + int(seconds * 1e9)
        while mono() < end:
            rclpy.spin_once(node, timeout_sec=0.02)

    if start != 'product':
        need = ['/cmd_vel/raw', '/cmd_vel/signed', '/cmd_vel/verified', '/pqc/verify_event']
        deadline = mono() + 15_000_000_000
        while not all(node.count_publishers(t) and node.count_subscribers(t) for t in need):
            if mono() > deadline:
                raise SystemExit('graph 未在 15 s 內齊全')
            rclpy.spin_once(node, timeout_sec=0.02)
        spin_for(2)
        if start == 'warm':
            for i in range(20):
                send(1_000_000 + i)
                spin_for(1 / rate)
            spin_for(0.3)
    state = {'n': 0}

    def tick():
        if state['n'] < count:
            send(state['n'])
            state['n'] += 1
    node.create_timer(1.0 / rate, tick)
    while state['n'] < count:
        rclpy.spin_once(node, timeout_sec=0.1)
    spin_for(1.0)
    dump()


def main():
    if ROLE == 'runner':
        return runner()
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    node = make_signer() if ROLE == 'signer' else make_verifier()
    REC['t_spin'] = mono()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        dump()


main()
