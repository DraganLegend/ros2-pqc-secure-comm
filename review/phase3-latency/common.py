"""量測架共用：DDS 接收時間、GC 紀錄、QoS 覆寫。只存在於量測架，不屬於產品。"""
import gc
import os
import time
from array import array

import rclpy.executors
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy

mono = time.perf_counter_ns


def realtime_offset() -> int:
    """CLOCK_REALTIME - CLOCK_MONOTONIC，取 9 次中夾擠最緊的一次。"""
    best = None
    for _ in range(9):
        a = mono(); r = time.time_ns(); b = mono()
        if best is None or b - a < best[0]:
            best = (b - a, r - (a + b) // 2)
    return best[1]


class Takes:
    """逐筆記錄 take：DDS 收到（REALTIME）、take 前後（MONOTONIC）與 linear.x。"""

    def __init__(self):
        self.received, self.begin, self.end, self.tag = array('q'), array('q'), array('q'), array('d')

    def take(self, sub):
        begin = mono()
        with sub.handle:
            info = sub.handle.take_message(sub.msg_type, sub.raw)
        if info is None:
            return None
        end = mono()
        msg = info[0]
        body = getattr(msg, 'command', msg)
        if hasattr(body, 'linear'):
            self.received.append(info[1]['received_timestamp'])
            self.begin.append(begin)
            self.end.append(end)
            self.tag.append(body.linear.x)
        return msg

    def install(self):
        takes = self
        rclpy.executors.Executor._take_subscription = lambda _self, sub: takes.take(sub)

    def arrays(self):
        return {'take_received_rt': self.received, 'take_begin': self.begin, 'take_end': self.end, 'take_tag': self.tag}


class GcLog:
    """gc.callbacks 只在真的發生回收時執行。"""

    def __init__(self):
        self.begin, self.end, self.generation = array('q'), array('q'), array('q')
        gc.callbacks.append(self._on_gc)

    def _on_gc(self, phase, info):
        if phase == 'start':
            self.begin.append(mono())
        else:
            self.end.append(mono())
            self.generation.append(info['generation'])

    def arrays(self):
        return {'gc_begin': self.begin, 'gc_end': self.end, 'gc_generation': self.generation}


def qos_factory(**kwargs):
    """以環境變數覆寫 QoS；未設定時與產品寫法相同。"""
    if os.environ.get('H_BEST_EFFORT'):
        kwargs['reliability'] = ReliabilityPolicy.BEST_EFFORT
    if os.environ.get('H_DEPTH'):
        kwargs['depth'] = int(os.environ['H_DEPTH'])
    return QoSProfile(**kwargs)


def runner_qos():
    return qos_factory(reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST, depth=100)
