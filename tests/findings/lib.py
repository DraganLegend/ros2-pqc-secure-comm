"""P1 發現測試的共用工具。只透過產品的公開介面（topic、參數、檔案、命令列）或產品類別本身互動。

失敗分類：
- finding 測試的目標斷言用 `assert`，失敗型別為 AssertionError。
- 前置條件一律用 need()，失敗型別為 HarnessError，不會被算成「重現了發現」。
"""
import contextlib
import copy
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import rclpy
import yaml
from geometry_msgs.msg import Twist
from rcl_interfaces.srv import SetParameters
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy
from rclpy.time import Time
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent
from ros2_pqc_signer.signer_node import SignerNode
from ros2_pqc_verifier.verifier_node import VerifierNode

WS = Path(os.environ.get('PQC_WS', '/ros2_ws'))
REPO = Path(os.environ.get('PQC_REPO', '/src'))
KEYS = Path(os.environ.get('PQC_TEST_KEYS', '/tmp/test-keys'))
PRIV = KEYS / 'signer/mldsa44_private.key'
STORE = KEYS / 'trust/trust_store.yaml'
SRC, KID = 'demo_source', 'demo_mldsa44_key_1'
S, MS = 10**9, 10**6
CODES = {0: 'OK', 1: 'SCHEMA', 2: 'ALG', 3: 'DIGEST_MISMATCH', 4: 'SIG_INVALID', 5: 'REPLAY',
         6: 'EXPIRED', 7: 'KEY_NOT_TRUSTED', 8: 'INTERNAL_ERROR'}
PROBE = 99  # 探針用的 payload_version：verifier 會回 SCHEMA_ERROR，不影響 replay 狀態


class HarnessError(RuntimeError):
    """測試架或前置條件不成立，與被測的發現無關。"""


def need(cond, why):
    if not cond:
        raise HarnessError(why)
    return cond


def twist(x=1.0, z=0.0):
    m = Twist()
    m.linear.x, m.angular.z = float(x), float(z)
    return m


def tmpdir():
    return Path(tempfile.mkdtemp(prefix='p1-'))


def write_store(path, *entries):
    """每個 entry 為 dict，未給的欄位使用測試金鑰的預設值。"""
    base = dict(source_id=SRC, key_id=KID, sig_scheme='ML_DSA_44',
                public_key_path=str(KEYS / 'trust/demo_source_mldsa44_pub.key'), enabled=True)
    Path(path).write_text(yaml.safe_dump({'trusted_keys': [{**base, **e} for e in entries]}, sort_keys=False))
    return Path(path)


# ---------- 行程內：直接執行產品節點的 callback ----------

class OffsetClock:
    """真實 ROS 時鐘加上可調偏移，用來模擬時鐘偏差、跳動與時間流逝。"""

    def __init__(self, real):
        self.real, self.offset = real, 0

    def now(self):
        t = self.real.now()
        return Time(nanoseconds=t.nanoseconds + self.offset, clock_type=t.clock_type)


class Recorder:
    def __init__(self):
        self.msgs = []

    def publish(self, m):
        self.msgs.append(copy.deepcopy(m))


@contextlib.contextmanager
def _node_args(args):
    """產品節點的建構子不收參數，所以在建立期間把 cli_args 交給 rclpy.Node。"""
    orig = Node.__init__

    def init(self, name, **kw):
        orig(self, name, cli_args=['--ros-args', *args], **kw)
    Node.__init__ = init
    try:
        yield
    finally:
        Node.__init__ = orig


def _make(cls, params, ns):
    args = ['-r', f'__ns:={ns}'] if ns else []
    for k, v in params.items():
        args += ['-p', f'{k}:={v}']
    with _node_args(args):
        node = cls()
    clk = OffsetClock(node.get_clock())
    node.get_clock = lambda: clk
    node.clk = clk
    return node


class LocalSigner:
    """產品 SignerNode，輸出改為記錄，不經 DDS。"""

    def __init__(self, ns=None, **params):
        self.node = _make(SignerNode, {'private_key_path': PRIV, **params}, ns)
        self.node._publisher = Recorder()
        self.node.destroy_subscription(self.node._subscription)

    def sign(self, x=1.0, offset_ns=0):
        """回傳 SignedTwist；signer 拒簽時回傳 None。"""
        out = self.node._publisher.msgs
        n = len(out)
        self.node.clk.offset = offset_ns
        self.node._on_raw_twist(x if isinstance(x, Twist) else twist(x))
        return out[-1] if len(out) > n else None


class LocalVerifier:
    """產品 VerifierNode，輸出改為記錄，不經 DDS。建立新物件等同重啟（狀態只在行程記憶體）。"""

    def __init__(self, ns=None, **params):
        self.node = _make(VerifierNode, {'trust_store_path': STORE, **params}, ns)
        self.node._event_publisher, self.node._verified_publisher = Recorder(), Recorder()
        self.node.destroy_subscription(self.node._subscription)

    @property
    def forwarded(self):
        return self.node._verified_publisher.msgs

    def feed(self, msg, offset_ns=0):
        """回傳 code、forwarded（本次是否轉送）與原始 event。"""
        need(msg is not None, 'signer 沒有輸出訊息')
        n = len(self.forwarded)
        self.node.clk.offset = offset_ns
        self.node._on_signed_twist(copy.deepcopy(msg))
        ev = self.node._event_publisher.msgs
        need(ev, 'verifier 沒有發出 event')
        return SimpleNamespace(code=CODES[ev[-1].result_code], forwarded=len(self.forwarded) > n, event=ev[-1])


# ---------- 行程外：啟動產品執行檔，以 DDS 互動 ----------

def qos(depth=1000):
    return QoSProfile(reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST, depth=depth)


class Proc:
    def __init__(self, cmd, **kw):
        self.path = tempfile.mktemp(prefix='node-', suffix='.log')
        self.p = subprocess.Popen([str(c) for c in cmd], stdout=open(self.path, 'w'), stderr=subprocess.STDOUT,
                                  start_new_session=True, env={**os.environ, 'PYTHONUNBUFFERED': '1'}, **kw)

    def alive(self):
        return self.p.poll() is None

    def text(self):
        return Path(self.path).read_text(errors='replace')

    def send(self, sig):
        self.p.send_signal(sig)

    def kill(self, sig=signal.SIGKILL):
        self.p.send_signal(sig)
        return self.p.wait(10)

    def cleanup(self):
        if self.alive():
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.p.pid, signal.SIGCONT)
                os.killpg(self.p.pid, signal.SIGINT)
            try:
                self.p.wait(8)
            except subprocess.TimeoutExpired:
                os.killpg(self.p.pid, signal.SIGKILL)
                self.p.wait(5)


def exe(pkg, name):
    return WS / f'install/{pkg}/lib/{pkg}/{name}'


class Rig:
    """旁聽所有 topic 並可發佈的測試節點。就緒一律以探針或實際資料流判斷，不用固定 sleep。"""

    def __init__(self):
        self.n = rclpy.create_node('p1_rig')
        self.signed, self.signed_t, self.events, self.verified, self.procs = [], [], [], [], []
        self.probe_id, self.probe_hits, self.warm = 0, {}, -1000.0
        self.raw = self.n.create_publisher(Twist, '/cmd_vel/raw', qos(100))
        self.inject = self.n.create_publisher(SignedTwist, '/cmd_vel/signed', qos(100))
        self.listeners = [
            self.n.create_subscription(SignedTwist, '/cmd_vel/signed', self._on_signed, qos()),
            self.n.create_subscription(VerificationEvent, '/pqc/verify_event', self._on_event, qos())]
        self.n.create_subscription(Twist, '/cmd_vel/verified', self.verified.append, qos())

    def _on_signed(self, m):
        if m.payload_version != PROBE:
            self.signed.append(m)
            self.signed_t.append(time.monotonic())

    def _on_event(self, m):
        if CODES[m.result_code] == 'SCHEMA':
            self.probe_hits[m.sequence] = self.probe_hits.get(m.sequence, 0) + 1
        else:
            self.events.append(m)

    def until(self, cond, timeout=10.0):
        end = time.monotonic() + timeout
        while not cond():
            if time.monotonic() > end:
                return False
            rclpy.spin_once(self.n, timeout_sec=0.01)
        return True

    def spin(self, sec):
        self.until(lambda: False, sec)

    def run(self, cmd, **kw):
        p = Proc(cmd, **kw)
        self.procs.append(p)
        return p

    def node(self, pkg, name, **params):
        args = []
        for k, v in params.items():
            args += ['-p', f'{k}:={v}']
        return self.run([exe(pkg, name), '--ros-args', *args])

    def signer(self, **params):
        return self.node('ros2_pqc_signer', 'signer_node', **{'private_key_path': PRIV, **params})

    def verifier(self, **params):
        return self.node('ros2_pqc_verifier', 'verifier_node', **{'trust_store_path': STORE, **params})

    def verifier_up(self, count=1, proc=None, timeout=20):
        """count 個 verifier 都回覆同一個探針才算就緒。proc 若已結束則回傳 False。"""
        first, end = self.probe_id + 1, time.monotonic() + timeout
        while time.monotonic() < end:
            if proc is not None and not proc.alive():
                return False
            m = SignedTwist()
            self.probe_id += 1
            m.payload_version, m.sequence = PROBE, self.probe_id
            self.inject.publish(m)
            self.spin(0.05)
            if any(i >= first and c >= count for i, c in self.probe_hits.items()):
                need(self.until(lambda: self.n.count_publishers('/cmd_vel/verified') >= count, 5), 'verified topic')
                self.spin(0.2)
                return True
        raise HarnessError(f'{timeout} s 內沒有 {count} 個 verifier 就緒')

    def signer_up(self, timeout=20):
        """送出唯一編號的 raw，直到看見它被簽出。會用掉幾個序號。"""
        seen, end = self.warm, time.monotonic() + timeout
        while time.monotonic() < end:
            self.warm -= 1
            self.raw.publish(twist(self.warm))
            self.spin(0.05)
            if any(self.warm <= m.command.linear.x < seen for m in self.signed):
                self.spin(0.2)
                return
        raise HarnessError(f'{timeout} s 內 signer 未就緒')

    def signer_matched(self, timeout=20):
        """等 signer 的兩個端點都配對，不送訊息，所以不會用掉序號（latency_runner 假設序號從 0 開始）。"""
        need(self.until(lambda: self.raw.get_subscription_count() >= 1
                        and self.n.count_publishers('/cmd_vel/signed') >= 2, timeout), 'signer 未配對')
        self.spin(1.0)

    def set_param(self, node, name, value):
        """經由參數服務設定，回傳 successful。"""
        c = self.n.create_client(SetParameters, f'/{node}/set_parameters')
        need(self.until(c.service_is_ready, 10), f'{node} 參數服務未就緒')
        f = c.call_async(SetParameters.Request(parameters=[Parameter(name, value=value).to_parameter_msg()]))
        need(self.until(f.done, 10), '參數服務沒有回應')
        return f.result().results[0].successful

    def chain_up(self, **signer_params):
        s, v = self.signer(**signer_params), self.verifier()
        self.verifier_up()
        self.signer_up()
        self.deliver_raw(-1.0)
        return s, v

    def got(self, x):
        return any(m.linear.x == x for m in self.verified)

    def deliver_raw(self, x, timeout=5):
        """前置條件用：raw 送出後必須抵達 verified。"""
        self.raw.publish(twist(x))
        need(self.until(lambda: self.got(x), timeout), f'raw x={x} 沒有抵達 verified')

    def deliver(self, msg, timeout=5):
        """直接送 SignedTwist，回傳 (result code, 是否轉送)。"""
        need(msg is not None, '沒有可送的訊息')
        e, v = len(self.events), len(self.verified)
        self.inject.publish(msg)
        need(self.until(lambda: len(self.events) > e, timeout), 'verifier 沒有回應 event')
        self.until(lambda: len(self.verified) > v, 0.3)
        return CODES[self.events[-1].result_code], len(self.verified) > v

    def close(self):
        for p in self.procs:
            p.cleanup()

