#!/usr/bin/env python3
"""兩個 verifier 共用同一個狀態檔（相同 robot_id，或只用 remap 區分輸出）時的寫檔競爭。直接呼叫產品的寫檔函式。"""
import multiprocessing as mp
import pathlib
import tempfile
import time
import types

from ros2_pqc_verifier.verifier_node import VerifierNode

P = pathlib.Path(tempfile.mkdtemp()) / 's'
END = time.time() + 8


def writer(q):
    errs = []
    log = types.SimpleNamespace(error=lambda m, **k: errs.append(m[:60]))
    me = types.SimpleNamespace(_clock_state_path=P, get_logger=lambda: log)
    n = 0
    while time.time() < END:
        VerifierNode._write_clock_state(me, time.time_ns())
        n += 1
    q.put((n, len(errs), errs[:1]))


for k in (1, 2):
    END = time.time() + 6
    q = mp.Queue()
    ps = [mp.Process(target=writer, args=(q,)) for _ in range(k)]
    [p.start() for p in ps]
    n = bad = 0
    while time.time() < END:
        try:
            t = P.read_text()
        except FileNotFoundError:
            continue
        n += 1
        bad += len(t) != 19
    print(f'{k} 個寫入者：寫入 (次數, 失敗, 例) {[q.get() for _ in ps]}；讀取 {n} 次，內容不完整 {bad}', flush=True)
