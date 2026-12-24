"""取代量測架的 node_host.py：記錄每秒檢查與寫檔的時間，並依 H_CLOCK 切換狀態檔。其餘交給原本的 node_host。"""
import os
import random
import runpy
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common

if sys.argv[1] == 'verifier':
    from ros2_pqc_verifier import verifier_node as module
    mode, node = os.environ['H_CLOCK'], module.VerifierNode
    if mode == 'off':
        sys.argv += ['-p', "clock_state_path:=''"]
    VARIANTS = ['none', 'write', 'thread', 'slow']
    ticks, writes, chosen = [], [], []
    housekeeping, save, write = node._housekeeping, node._save_clock_state, node._write_clock_state
    pick, real_fsync = random.Random(int(os.environ['ROS_DOMAIN_ID'])), os.fsync

    def timed_housekeeping(self):
        assert (self._clock_state_path is None) == (mode == 'off')
        chosen.append(pick.randrange(4) if mode == 'mix' else VARIANTS.index({'off': 'none', 'auto': 'write'}[mode]))
        begin = common.mono()
        housekeeping(self)
        ticks.append((begin, common.mono()))

    def chosen_save(self):
        variant = VARIANTS[chosen[-1]]
        if variant == 'thread':
            threading.Thread(target=lambda: None, daemon=True).start()
        elif variant != 'none' or mode == 'off':
            os.fsync = (lambda _fd: time.sleep(0.3)) if variant == 'slow' else real_fsync
            save(self)

    def timed_write(self, now_ns):
        begin = common.mono()
        write(self, now_ns)
        writes.append((begin, common.mono()))

    node._housekeeping, node._save_clock_state, node._write_clock_state = timed_housekeeping, chosen_save, timed_write
    arrays = common.GcLog.arrays
    common.GcLog.arrays = lambda self: {**arrays(self), 'ticks': ticks, 'writes': writes, 'chosen': chosen}
sys.argv[0] = str(HERE / 'node_host_original.py')
runpy.run_path(sys.argv[0], run_name='__main__')
