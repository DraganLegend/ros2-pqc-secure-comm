#!/usr/bin/env python3
"""送出端與接收端。以固定排程送出（不等前一筆回來），自己編號，寫在 linear.x。

用法：runner.py <輸出.npz>
  R_RATE    每秒筆數
  R_START   product：建好就送；matched：等四個 topic 都配對後再靜置 1 秒
  R_WARM    暖機筆數（切分規則見 PLAN.md）
  R_COUNT   穩定期筆數
  R_GRACE   送完後最多再等幾秒；超過仍未收到就計為遺失
  R_PIDS    逗號分隔的 signer,verifier PID，用來讀 schedstat
GC 在本行程一律關閉，所有條件相同，避免量測端自己的 GC 混入結果。
"""
import gc
import glob
import os
import sys

import numpy as np
import rclpy
from geometry_msgs.msg import Twist
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
from common import mono
from ros2_pqc_interfaces.msg import VerificationEvent

RATE, START = float(os.environ['R_RATE']), os.environ['R_START']
WARM, COUNT = int(os.environ['R_WARM']), int(os.environ['R_COUNT'])
PIDS = [p for p in os.environ.get('R_PIDS', '').split(',') if p]
TOTAL = WARM + COUNT
TOPICS = ['/cmd_vel/raw', '/cmd_vel/signed', '/cmd_vel/verified', '/pqc/verify_event']


def sched_snapshot():
    """每個 PID 一列：CPU 執行 ns、可執行但在等 CPU 的 ns、自願與非自願切換次數（全部執行緒加總）。"""
    rows = []
    for pid in PIDS:
        run = wait = voluntary = involuntary = 0
        for task in glob.glob(f'/proc/{pid}/task/*'):
            a, b, _ = open(task + '/schedstat').read().split()
            run += int(a); wait += int(b)
            for line in open(task + '/status'):
                if line.startswith('voluntary_ctxt'):
                    voluntary += int(line.split()[1])
                elif line.startswith('nonvoluntary_ctxt'):
                    involuntary += int(line.split()[1])
        rows.append([run, wait, voluntary, involuntary])
    return rows


def cpu_steal():
    return int(open('/proc/stat').readline().split()[8])  # 單位 USER_HZ


def main():
    takes = common.Takes()
    takes.install()
    rclpy.init()
    node = Node('p3_runner')
    qos = common.runner_qos()
    publisher = node.create_publisher(Twist, '/cmd_vel/raw', qos)
    scheduled, sent0, sent1, verified, duplicates = (np.zeros(TOTAL, np.int64) for _ in range(5))
    events = []

    def on_verified(msg):
        now = mono()
        i = int(msg.linear.x)
        if verified[i]:
            duplicates[i] += 1
        else:
            verified[i] = now

    node.create_subscription(Twist, '/cmd_vel/verified', on_verified, qos)
    node.create_subscription(
        VerificationEvent, '/pqc/verify_event',
        lambda m: events.append((mono(), m.sequence, m.result_code, m.verify_ns, m.age_ns)), qos)
    executor = SingleThreadedExecutor()
    executor.add_node(node)

    def spin_until(deadline, done=lambda: False):
        while (left := deadline - mono()) > 0 and not done():
            executor.spin_once(timeout_sec=left / 1e9)

    if START == 'matched':
        deadline = mono() + 20_000_000_000
        while not all(node.count_publishers(t) and node.count_subscribers(t) for t in TOPICS):
            if mono() > deadline:
                raise SystemExit('20 秒內沒有配對完成')
            executor.spin_once(timeout_sec=0.01)
        spin_until(mono() + 1_000_000_000)
    gc.collect()
    gc.disable()
    offset = common.realtime_offset()
    period = 1e9 / RATE
    msg = Twist()
    msg.angular.z = 0.1
    before, steal = sched_snapshot(), cpu_steal()

    t0 = mono() + 2_000_000
    for i in range(TOTAL):
        if i == WARM:
            before, steal = sched_snapshot(), cpu_steal()
        due = t0 + int(i * period)
        spin_until(due)
        msg.linear.x = float(i)
        scheduled[i] = due
        sent0[i] = mono()
        publisher.publish(msg)
        sent1[i] = mono()
    after, steal_after = sched_snapshot(), cpu_steal()
    spin_until(mono() + int(float(os.environ['R_GRACE']) * 1e9), lambda: verified.all() and len(events) >= TOTAL)

    np.savez(sys.argv[1], warm=WARM, rate=RATE, scheduled=scheduled, sent0=sent0, sent1=sent1, verified=verified,
             duplicates=duplicates, events=np.array(events, np.int64).reshape(-1, 5),
             offset=[offset, common.realtime_offset()],
             sched=np.array([before, after]), steal_ticks=steal_after - steal,
             **{k: np.array(v) for k, v in takes.arrays().items()})
    os._exit(0)


main()
