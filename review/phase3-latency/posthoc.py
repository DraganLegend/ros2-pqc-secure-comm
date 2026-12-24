#!/usr/bin/env python3
"""正式量測之後才加的兩項補充檢查（不在 PLAN.md 內，報告中另外標示）。用法：posthoc.py <輸出目錄>

1. 用 gc.get_stats() 獨立計數：直接執行產品的 main()，計時關閉與開啟各送 10,100 筆，看期間回收幾次。
   不使用 node_host.py 的 gc.callbacks 紀錄，用來排除「紀錄方式漏掉」這個解釋。
2. 計時包裝本身的成本：把被包裝的函式換成空函式，比較有無包裝的每筆時間。不含 DDS 與密碼運算。
"""
import gc
import importlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent


def node(role, stats):
    module = importlib.import_module(f'ros2_pqc_{role}.{role}_node')

    def sample():
        with open(stats, 'w', buffering=1) as out:
            while True:
                out.write(json.dumps([time.perf_counter_ns(), [g['collections'] for g in gc.get_stats()]]) + '\n')
                time.sleep(0.5)

    threading.Thread(target=sample, daemon=True).start()
    sys.argv = [role] + sys.argv[4:]
    module.main()


def gc_probe(timing):
    import numpy as np
    import run_matrix as m
    work = m.new_dir()
    env = {**m.base_env('new'), 'ROS_DOMAIN_ID': '77' if timing else '78', 'R_RATE': '100', 'R_START': 'matched',
           'R_GRACE': '3', 'R_WARM': '100', 'R_COUNT': '10000'}
    env.pop('ROS2_PQC_TIMING_DIR', None)
    if timing:
        env['ROS2_PQC_TIMING_DIR'] = str(work)
    params = {'signer': f'private_key_path:={m.KEYS}/signer/mldsa44_private.key',
              'verifier': f'trust_store_path:={m.KEYS}/trust/trust_store.yaml'}
    procs = [subprocess.Popen([sys.executable, __file__, 'node', role, str(work / f'{role}.gc'), '--ros-args', '-p', params[role]], env=env)
             for role in params]
    try:
        subprocess.run([sys.executable, str(HERE / 'runner.py'), str(work / 'runner.npz')], env=env, check=True)
        time.sleep(1.5)  # 讓取樣執行緒在最後一筆之後至少再寫一次
    finally:
        for proc in procs:
            m.stop(proc)
    run = np.load(work / 'runner.npz')
    first, last = int(run['sent0'][0]), int(run['verified'].max())
    out = {'timing': timing, 'verified': int((run['verified'] > 0).sum())}
    for role in params:
        rows = [json.loads(line) for line in open(work / f'{role}.gc') if line.endswith('\n')]
        before = [c for t, c in rows if t < first][-1]
        after = [c for t, c in rows if t > last][0]
        out[role] = {'before_first_message': before, 'after_last_message': after}
    return out


def wrapper_cost():
    sys.path.insert(0, '/ws_new/src/ros2_pqc_crypto')
    import run_matrix as m
    from ros2_pqc_crypto import timing
    work = m.new_dir()
    os.environ[timing.TIMING_DIR_ENV] = str(work)
    nop = lambda *a, **k: None
    rounds, count = 5, 100_000

    def make(role):
        n = SimpleNamespace(_adapter=SimpleNamespace(build_canonical_bytes=nop), _backend=SimpleNamespace(sign=nop, verify=nop),
                            _private_key=b'x', _publisher=SimpleNamespace(publish=nop), _sequence=0, _subscription=SimpleNamespace(),
                            _trust_store=SimpleNamespace(get_public_key=nop), _verified_publisher=SimpleNamespace(publish=nop),
                            _event_publisher=SimpleNamespace(publish=nop), get_logger=lambda: SimpleNamespace(warning=print))
        event = SimpleNamespace(result_code=0)

        def signer(msg):
            n._adapter.build_canonical_bytes(msg); n._backend.sign(1, 2); n._publisher.publish(msg)

        def verifier(msg):
            n._trust_store.get_public_key(); n._adapter.build_canonical_bytes(msg); n._backend.verify(1, 2, 3)
            n._verified_publisher.publish(msg); n._event_publisher.publish(event)

        n._subscription.callback = signer if role == 'signer' else verifier
        return n

    twist = SimpleNamespace(linear=SimpleNamespace(x=1.0))
    signed = SimpleNamespace(sequence=1, command=twist)
    out = {}
    for role, msg, attach in (('signer', twist, timing.attach_signer_timing), ('verifier', signed, timing.attach_verifier_timing)):
        plain, wrapped = make(role), make(role)
        attach(wrapped)
        assert wrapped._subscription.callback is not plain._subscription.callback and list(work.glob(f'{role}.bin'))
        costs = []
        for _ in range(rounds):
            spent = []
            for target in (plain, wrapped):
                call = target._subscription.callback
                begin = time.perf_counter_ns()
                for _ in range(count):
                    call(msg)
                spent.append((time.perf_counter_ns() - begin) / count / 1000)
            costs.append(round(spent[1] - spent[0], 3))
        out[role + '_added_us_per_message'] = costs
    return out


if __name__ == '__main__':
    if sys.argv[1] == 'node':
        node(sys.argv[2], sys.argv[3])
    else:
        sys.path.insert(0, str(HERE))
        result = {'wrapper_cost': wrapper_cost(), 'gc': [gc_probe(False), gc_probe(True)]}
        text = json.dumps(result, indent=1)
        Path(sys.argv[1], 'posthoc.json').write_text(text + '\n')
        print(text)
