"""容器內執行。用法：patch.py <工作區> A|C|B|B_nowait|B_nolog|B_mix。所有工作區都輸出就緒時間。
B_mix：同一個 verifier 行程內，依訊息隨機改用四種 callback 之一（A、C、B、B 但只讀一次時鐘），其餘元件都是 B 的。"""
import sys
from pathlib import Path
w, kind = Path(sys.argv[1]), sys.argv[2]
def edit(p, *pairs, out=None):
    s = p.read_text()
    for a, b in pairs:
        assert s.count(a) == 1, (p, a, s.count(a)); s = s.replace(a, b)
    (out or p).write_text(s)
def node(ws, r): return Path(ws) / f'src/ros2_pqc_{r}/ros2_pqc_{r}/{r}_node.py'
V, S = node(w, 'verifier'), node(w, 'signer')
if kind == 'B_mix':  # 先由未修改的 A、C、B 取得 callback 原始碼
    alt = w / 'alt'; alt.mkdir()
    for v in 'ACB': (alt / f'{v}.py').write_text(node(f'/orig_{v}', 'verifier').read_text())
    edit(alt / 'B.py', ('        self._check_clock_step(now_ns)\n        age_ns = now_ns - source_stamp_ns\n', '        age_ns = now_ns - source_stamp_ns\n'),
         ('    def _check_freshness(self, msg: SignedTwist, source_stamp_ns: int) -> tuple:', '    def _check_freshness_1(self, msg: SignedTwist, source_stamp_ns: int, now_ns: int) -> tuple:'),
         ('        now_ns = self.get_clock().now().nanoseconds\n        age_ns = now_ns - source_stamp_ns\n', '        age_ns = now_ns - source_stamp_ns\n'),
         ('self._check_freshness(msg, source_stamp_ns)', 'self._check_freshness_1(msg, source_stamp_ns, now_ns)'),
         ('        age_ns = max(0, now_ns - source_stamp_ns)\n', '        age_ns = max(0, now_ns - source_stamp_ns)\n        self._check_clock_step(now_ns)\n'), out=alt / 'B1.py')
    edit(V, ('        attach_verifier_timing(self)\n', f"""        import importlib.util, random
        fns = []
        for name in ('A', 'C', 'B', 'B1'):
            spec = importlib.util.spec_from_file_location('alt_' + name, f'{alt}/' + name + '.py')
            module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            fns.append(module.VerifierNode._on_signed_twist)
            if name == 'B1': VerifierNode._check_freshness_1 = module.VerifierNode._check_freshness_1
        pick = random.Random(20261224).choices(range(4), k=200000)
        self._subscription.callback = lambda msg: fns[pick[int(msg.command.linear.x)]](self, msg)
        attach_verifier_timing(self)
"""))
if kind == 'B_nowait':
    edit(V, ('        time.sleep(self._max_future_skew_ns / 1e9)\n', ''), ("""        self._not_before_ns = max(
            self.get_clock().now().nanoseconds + self._max_future_skew_ns, self._last_known_time_ns()
        )
""", '        self._not_before_ns = self._last_known_time_ns()\n'))
if kind == 'B_nolog':  # 只拿掉啟動時新增的一行 info 日誌
    edit(V, ("            self.get_logger().info('Trust store loaded.')\n", '')); edit(S, ("        self.get_logger().info('Private key loaded.')\n", ''))
for p, r in ((V, 'verifier'), (S, 'signer')):
    edit(p, (f'        attach_{r}_timing(self)\n', f"        attach_{r}_timing(self)\n        print('READY {r}', time.perf_counter_ns(), flush=True)\n"))
