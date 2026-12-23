"""容器內執行：由 A=8a226d5、B=c965a7e 產生只差一處的變體。所有工作區都加上就緒時間輸出（寫到 log）。用法：patch.py <工作區> <變體>"""
import sys
from pathlib import Path
w, kind = Path(sys.argv[1]), sys.argv[2]
def edit(p, *pairs):
    s = p.read_text()
    for a, b in pairs:
        assert s.count(a) == 1, (p, a, s.count(a)); s = s.replace(a, b)
    p.write_text(s)
V, S = (w / f'src/ros2_pqc_{r}/ros2_pqc_{r}/{r}_node.py' for r in ('verifier', 'signer'))
for p, r in ((V, 'verifier'), (S, 'signer')):
    edit(p, (f'        attach_{r}_timing(self)\n', f"        attach_{r}_timing(self)\n        print('READY {r}', time.perf_counter_ns(), flush=True)\n"))
SUB = '        self._subscription = self.create_subscription(\n'
SLEEP = '        time.sleep(self._max_future_skew_ns / 1e9)\n'
NB = """        self._not_before_ns = max(
            self.get_clock().now().nanoseconds + self._max_future_skew_ns, self._last_known_time_ns()
        )
"""
if kind == 'A_wait': edit(V, (SUB, '        time.sleep(0.1)\n' + SUB))           # 修正前，只加 100 ms 等待
if kind == 'B_nowait': edit(V, (SLEEP, ''), (NB, '        self._not_before_ns = self._last_known_time_ns()\n'))  # 修正後，只拿掉就緒等待與對應的時間下限
if kind == 'B_wait200': edit(V, (SLEEP, SLEEP + '        time.sleep(0.1)\n'))         # 修正後，再多等 100 ms
if kind == 'B_tick':  # 修正後，只記錄每秒檢查的起訖
    edit(V, ('    def _housekeeping(self) -> None:\n', '    def _housekeeping(self) -> None:\n        begin = time.perf_counter_ns()\n        self._housekeeping_body()\n'
             "        self.__dict__.setdefault('_ticks', []).append((begin, time.perf_counter_ns()))\n\n    def _housekeeping_body(self) -> None:\n"),
            ('    finally:\n', "    finally:\n        print('TICKS', getattr(node, '_ticks', []), flush=True)\n"))
if kind == 'B_notick': edit(V, ('        self._housekeeping_timer = self.create_timer(\n            1.0,', '        self._housekeeping_timer = self.create_timer(\n            1e6,'))
