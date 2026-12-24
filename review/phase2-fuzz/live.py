"""真實 verifier_node 子行程的測試架（經 DDS）。

/cmd_vel/verified 與 /pqc/verify_event 的相對順序沒有保證，所以每批訊息最後都送一筆哨兵：
同一 publisher 到同一 subscriber 會依序交付，兩個 topic 都看到哨兵後，前面的結果必定已收齊，不需要猜等待時間。
哨兵使用獨立身分，本身也證明節點仍在處理合法訊息。每批最多 9 筆，低於 verifier 的佇列深度 10，避免觸發 P1-15。
"""
import atexit, os, subprocess, sys, tempfile, time
import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent

import cdr
from harness import Keys, bits, twist_bits
from spec import OK, U32, Msg

EXE = '/ros2_ws/install/ros2_pqc_verifier/lib/ros2_pqc_verifier/verifier_node'
EPOCHS = 400
MAX_BATCH = 9


class Live(Node):
    def __init__(self):
        super().__init__('pqc_fuzz_live')
        self.keys = Keys(epochs=EPOCHS)
        q = QoSProfile(depth=200, reliability=ReliabilityPolicy.RELIABLE)
        self.pub = self.create_publisher(SignedTwist, '/cmd_vel/signed', q)
        self.events, self.verified, self.epoch, self.beacon = [], [], 0, 0
        self.create_subscription(VerificationEvent, '/pqc/verify_event', self.events.append, q)
        self.create_subscription(Twist, '/cmd_vel/verified', lambda t: self.verified.append(twist_bits(t)), q)
        # VERIFIER_MODULE=1：改以 PYTHONPATH 中的模組啟動，供突變檢查使用；平常執行安裝好的執行檔
        self.max_ttl = U32     # 就緒時刻與 2 秒前的測試需要長 TTL；上限本身由 V1、V4 檢查
        cmd = ([sys.executable, '-c', 'from ros2_pqc_verifier.verifier_node import main; main()']
               if os.environ.get('VERIFIER_MODULE') else [EXE])
        self.logfile = tempfile.NamedTemporaryFile(prefix='verifier_', suffix='.log', delete=False)
        started = time.time_ns()
        self.proc = subprocess.Popen(cmd + ['--ros-args', '-p', f'trust_store_path:={self.keys.store}',
                                      '-p', f'max_ttl_ms:={self.max_ttl}'],
                                     stdout=self.logfile, stderr=self.logfile)
        atexit.register(self.proc.kill)           # 測試中途失敗時也不留下節點
        ready = self.until(lambda: self.pub.get_subscription_count() == 1
                           and self.count_publishers('/pqc/verify_event') == 1
                           and self.count_publishers('/cmd_vel/verified') == 1, 30)
        assert ready, 'verifier 未就緒'
        tries = 6 if os.environ.get('VERIFIER_MODULE') else 20
        for _ in range(tries):                    # 雙向配對完成前可能漏收，以探針確認
            self.events.clear(), self.verified.clear()
            if self._sentinel(1.0):
                self.ready = (started, time.time_ns())
                time.sleep(2.1)           # 測試會用 2 秒前的時間戳，須晚於就緒時刻
                return
        raise AssertionError('探針沒有回應')

    def until(self, cond, timeout):
        end = time.monotonic() + timeout
        while not cond() and time.monotonic() < end and self.proc.poll() is None:
            rclpy.spin_once(self, timeout_sec=0.05)
        return cond()

    def next_epoch(self):
        """換一組沒用過的身分，等於取得空的重放狀態，不必重啟節點。"""
        self.epoch += 1
        assert self.epoch < EPOCHS, '身分用完，請調低樣本數'
        return self.epoch

    def _sentinel(self, timeout):
        self.beacon += 1
        now = time.time_ns()
        source, key, _, kid = self.keys.identities(0)[1]
        cmd = (bits(float(self.beacon)),) + (bits(12345.0),) * 5
        m = self.keys.sign(Msg(cmd=cmd, sec=now // 10**9, nsec=now % 10**9, seq=self.beacon, ttl=U32, source=source,
                               key=key), kid)
        self.pub.publish(cdr.encode(vars(m)))
        is_mine = lambda e: (e.source_id, e.key_id, e.sequence, e.result_code) == (source, key, self.beacon, OK)
        return self.until(lambda: any(map(is_mine, self.events)) and cmd in self.verified, timeout) and (is_mine, cmd)

    def batch(self, raws):
        """送出一批封包加哨兵，回傳哨兵之前的 (events, verified)。"""
        assert len(raws) <= MAX_BATCH
        self.events.clear(), self.verified.clear()
        for raw in raws:
            self.pub.publish(raw)
        got = self._sentinel(10)
        assert self.proc.poll() is None, f'verifier 結束，returncode={self.proc.returncode}，log={self.logfile.name}'
        assert got, '畸形輸入之後，合法哨兵沒有被處理'
        is_mine, cmd = got
        assert is_mine(self.events[-1]) and self.verified[-1] == cmd
        return self.events[:-1], self.verified[:-1]

    def rss_mib(self):
        for line in open(f'/proc/{self.proc.pid}/status'):
            if line.startswith('VmRSS'):
                return int(line.split()[1]) // 1024

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:     # N-01：閒置的 rclpy 節點偶爾不理會 SIGTERM，另由 sigterm_probe.py 量測
                print('N-01：verifier 未在 10 秒內回應 SIGTERM，改用 SIGKILL')
                self.proc.kill()
                self.proc.wait(10)
