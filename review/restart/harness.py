"""重啟測試共用工具：啟動真正的 signer/verifier 執行檔，並旁聽、重送 topic。"""
import os, signal, subprocess, threading, time
import rclpy
from geometry_msgs.msg import Twist
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent

WS = '/ros2_ws'
CFG = f'{WS}/src/ros2_pqc_bringup/config'
PROBE = 99   # 探針用的 payload_version：verifier 只回 SCHEMA_ERROR，不碰重放狀態
KEYS = f'{WS}/src/keys'
CODES = {0: 'OK', 1: 'SCHEMA', 2: 'ALG', 3: 'DIGEST', 4: 'SIG_INVALID', 5: 'REPLAY',
         6: 'EXPIRED', 7: 'KEY_NOT_TRUSTED', 8: 'INTERNAL'}


def qos(depth=1000, durability=DurabilityPolicy.VOLATILE):
    return QoSProfile(reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST,
                      depth=depth, durability=durability)


def log(*a):
    print(*a, flush=True)


class Proc:
    def __init__(self, kind, params, env):
        self.log = f'/tmp/{kind}-{os.getpid()}-{time.time_ns()}.log'
        cmd = [f'{WS}/install/ros2_pqc_{kind}/lib/ros2_pqc_{kind}/{kind}_node', '--ros-args',
               '--params-file', f'{CFG}/{kind}.yaml']
        for k, v in params.items():
            cmd += ['-p', f'{k}:={v}']
        self.t0 = time.time()
        self.p = subprocess.Popen(cmd, stdout=open(self.log, 'w'), stderr=subprocess.STDOUT,
                                  env={**os.environ, **env})

    def kill(self, sig=signal.SIGKILL):
        self.p.send_signal(sig)
        rc = self.p.wait(10)
        self.t_end = time.time()
        return rc

    def output(self):
        lines = open(self.log).read().splitlines()
        return [l for l in lines if 'ERROR' in l or 'Error' in l]


class Bench:
    def __init__(self, name):
        rclpy.init()
        self.node = rclpy.create_node('restart_probe')
        self.lock = threading.Lock()
        self.events, self.signed, self.verified = [], [], []
        self._seen, self._procs = set(), []
        self.x, self.probe_id, self.probes = 0, 0, {}
        n = self.node
        self.raw = n.create_publisher(Twist, '/cmd_vel/raw', qos(10))
        self.inject = n.create_publisher(SignedTwist, '/cmd_vel/signed', qos())
        n.create_subscription(SignedTwist, '/cmd_vel/signed', self._on_signed, qos())
        n.create_subscription(VerificationEvent, '/pqc/verify_event', self._on_event, qos())
        n.create_subscription(Twist, '/cmd_vel/verified',
                              lambda m: self.verified.append((time.time(), m.linear.x)), qos())
        self.ex = SingleThreadedExecutor()
        self.ex.add_node(n)
        self.th = threading.Thread(target=self._spin, daemon=True)
        self.th.start()
        log(f'### {name}')

    def _spin(self):
        try:
            self.ex.spin()
        except ExternalShutdownException:
            pass

    def _on_signed(self, m):
        if m.payload_version == PROBE:
            return
        key = (m.sequence, m.source_stamp.sec, m.source_stamp.nanosec)
        if key not in self._seen:           # 略過自己重送的副本
            self._seen.add(key)
            self.signed.append((time.time(), m))

    def _on_event(self, m):
        if m.result_code == 1:
            self.probes[m.sequence] = self.probes.get(m.sequence, 0) + 1
            return
        self.events.append((time.time(), m.sequence, m.result_code, m.age_ns, m.reason))

    def signer(self, env=None, **params):
        return self._start('signer', {'private_key_path': f'{KEYS}/signer/mldsa44_private.key', **params}, env)

    def verifier(self, env=None, **params):
        return self._start('verifier', {'trust_store_path': f'{KEYS}/trust/trust_store.yaml', **params}, env)

    def _start(self, kind, params, env):
        p = Proc(kind, params, env or {})
        self._procs.append(p); self.probes.clear()
        return p

    def verifier_ready(self, n=1, timeout=15):
        """n 個 verifier 都對同一個探針回覆 event，才算就緒（雙向都通）。"""
        end = time.time() + timeout
        while time.time() < end:
            m = SignedTwist(); m.payload_version = PROBE; m.sequence = self.probe_id = self.probe_id + 1
            self.inject.publish(m); time.sleep(.05)
            if any(c >= n for c in list(self.probes.values())[-20:]) and max(self.probes) > self.probe_id - 5:
                time.sleep(.3); self.probes.clear(); return
        raise TimeoutError('verifier not ready')

    def signer_ready(self, timeout=15):
        """送 raw 直到新 signer 簽出訊息。會用掉幾個序號，回傳用掉的筆數。"""
        t, n0 = time.time(), self.x
        while time.time() < t + timeout:
            self.send(1, 1000); time.sleep(.05)
            if any(x > t for x, _ in self.signed[-3:]):
                time.sleep(.3); return self.x - n0
        raise TimeoutError('signer not ready')

    def wait_match(self):
        self.verifier_ready(); self.signer_ready()

    def send(self, n, hz):
        """送出 n 筆 raw 指令；linear.x 是全程唯一的編號。"""
        nxt = time.time()
        for _ in range(n):
            m = Twist(); m.linear.x = float(self.x); self.x += 1
            self.raw.publish(m)
            nxt += 1 / hz
            time.sleep(max(0, nxt - time.time()))

    def since(self, t):
        return [e for e in list(self.events) if e[0] >= t]

    def codes(self, evs):
        out = {}
        for e in evs:
            out[CODES[e[2]]] = out.get(CODES[e[2]], 0) + 1
        return out

    def close(self):
        for p in self._procs:
            if p.p.poll() is None:
                p.p.send_signal(signal.SIGCONT)
                p.kill()
        rclpy.shutdown(); self.th.join(5)
