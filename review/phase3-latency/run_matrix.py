#!/usr/bin/env python3
"""依序執行量測矩陣。可中斷續跑：已有結果檔的（條件, 回合）會跳過。

用法：run_matrix.py <結果目錄> [--blocks 5] [--count 10000] [--starts 100] [條件或組名 ...]
組名：overhead、stable、cold、slow、floor。未指定時全部執行。
同一回合內的條件順序以固定種子打亂，全程不平行。
"""
import argparse
import importlib.util
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
KEYS = os.environ.get('P3_KEYS', '/ros2_ws/src/keys')
WS = {'orig': os.environ.get('P3_WS_ORIG', '/ws_orig'), 'new': os.environ.get('P3_WS_NEW', '/ws_new')}
WARM = 100

# 額外負擔：直接執行產品的執行檔，不經 node_host。鍵為 (工作區, 是否開啟計時)。
OVERHEAD = {'ovh_original': ('orig', False), 'ovh_off': ('new', False), 'ovh_on': ('new', True)}
UDP = {'FASTDDS_BUILTIN_TRANSPORTS': 'UDPv4'}
# 名稱: (環境變數, signer／verifier／runner 的命令前綴, CPU 負載數)
STABLE = {
    'base': ({}, [], 0),
    'gc_off': ({'H_GC': 'off'}, [], 0),
    'exec_multi': ({'H_EXEC': 'multi'}, [], 0),
    'exec_poll': ({'H_EXEC': 'poll'}, [], 0),
    'nice': ({}, ['nice', '-n', '-20'], 0),
    'best_effort': ({'H_BEST_EFFORT': '1'}, [], 0),
    'depth100': ({'H_DEPTH': '100'}, [], 0),
    'udp': (UDP, [], 0),
    'nocrypto': ({'H_NOCRYPTO': '1'}, [], 0),
    'burn8': ({}, [], 8),
    'burn8_nice': ({}, ['nice', '-n', '-20'], 8),
}
SLOW = {'base20': ({'R_RATE': '20'}, [], 0)}
COLD = {
    'cold_product': ({'R_START': 'product'}, [], 0),
    'cold_ack10': ({'R_START': 'product', 'FASTRTPS_DEFAULT_PROFILES_FILE': str(HERE / 'ack10.xml')}, [], 0),
    'cold_ack200': ({'R_START': 'product', 'FASTRTPS_DEFAULT_PROFILES_FILE': str(HERE / 'ack200.xml')}, [], 0),
    'cold_matched': ({}, [], 0),
    'cold_precall': ({'H_PRECALL': '1'}, [], 0),
}
GROUPS = {'overhead': list(OVERHEAD), 'stable': list(STABLE), 'cold': list(COLD), 'slow': list(SLOW), 'floor': ['floor']}
state = {'domain': 0, 'sigkill': 0}
ENCLAVE, SECURE = {}, {}  # 只有 SROS2 開關比較會設定，見 sros2_ab.py
timing_modules = {}


def base_env(workspace):
    """取得 source install/setup.bash 之後的環境，只做一次。"""
    if workspace not in state:
        text = subprocess.run(
            ['bash', '-c', f'source /opt/ros/humble/setup.bash && source {WS[workspace]}/install/setup.bash && env -0'],
            check=True, capture_output=True).stdout.decode()
        state[workspace] = dict(item.split('=', 1) for item in text.split('\0') if '=' in item)
    return state[workspace]


def stop(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            state['sigkill'] += 1
            proc.kill()
            proc.wait()


def launch(name, work, *, warm, count, start):
    """啟動 signer、verifier、runner 各一次並等到全部結束，回傳合併後的陣列。"""
    state['domain'] = state['domain'] % 100 + 1
    host = name not in OVERHEAD
    workspace, timing = ('new', True) if host else OVERHEAD[name]
    extra, prefix, burners = ({}, [], 0) if not host else {**STABLE, **SLOW, **COLD}[name]
    env = {**base_env(workspace), 'ROS_DOMAIN_ID': str(state['domain']), 'PYTHONDONTWRITEBYTECODE': '1',
           'R_RATE': '100', 'R_START': start, 'R_GRACE': '3' if count else '1.5', **extra, 'R_WARM': str(warm), 'R_COUNT': str(count)}
    env.pop('ROS2_PQC_TIMING_DIR', None)
    # 每次啟動用新的 ROS_HOME，verifier 的時鐘狀態檔不會影響下一次。放在容器的磁碟而非 tmpfs，fsync 才有實際成本。
    home = Path(tempfile.mkdtemp(prefix='p3-home-', dir='/var/tmp'))
    env['ROS_HOME'] = str(home)
    env.update(SECURE.get(name[0], {}))
    enclave = {role: ['--ros-args', '--enclave', path] for role, path in ENCLAVE.items()}
    if timing:
        env.update(ROS2_PQC_TIMING_DIR=str(work), ROS2_PQC_TIMING_CAPACITY=str(warm + count + 8))
    params = {'signer': f'private_key_path:={KEYS}/signer/mldsa44_private.key',
              'verifier': f'trust_store_path:={KEYS}/trust/trust_store.yaml'}
    burn = [subprocess.Popen([sys.executable, '-c', 'while True: pass']) for _ in range(burners)]
    procs = {}
    try:
        with open(work / 'log.txt', 'w') as log:
            for role in ('signer', 'verifier'):
                if host:
                    cmd = [sys.executable, str(HERE / 'node_host.py'), role, str(work / f'{role}.npz'), '-p', params[role]]
                else:
                    exe = f'{WS[workspace]}/install/ros2_pqc_{role}/lib/ros2_pqc_{role}/{role}_node'
                    cmd = [exe, '--ros-args', '-p', params[role]]
                procs[role] = subprocess.Popen(prefix + cmd + enclave.get(role, []), env=env, stdout=log, stderr=log)
            env['R_PIDS'] = ','.join(str(procs[r].pid) for r in ('signer', 'verifier'))
            runner = subprocess.Popen(prefix + [sys.executable, str(HERE / 'runner.py'), str(work / 'runner.npz')] + enclave.get('runner', []),
                                      env=env, stdout=log, stderr=log)
            procs['runner'] = runner
            code = runner.wait(timeout=60 + 2 * (warm + count) / float(env['R_RATE']))
    finally:
        for proc in procs.values():
            stop(proc)
        for proc in burn:
            proc.kill()
            proc.wait()
    if code:
        raise RuntimeError(f'{name}: runner 離開碼 {code}\n' + (work / 'log.txt').read_text()[-2000:])
    states = [p for p in home.glob('ros2_pqc/clock_state.*') if p.suffix != '.tmp']
    if ENCLAVE:
        import sros2_ab
        sros2_ab.assert_loaded(name, (work / 'log.txt').read_text())
    data = {f'runner_{k}': v for k, v in np.load(work / 'runner.npz').items()}
    data['clock_state_files'] = np.int64(len(states))
    for role in ('signer', 'verifier'):
        if host:
            data.update({f'{role}_{k}': v for k, v in np.load(work / f'{role}.npz.done').items()})
        if timing:
            data.update(read_timing(work / f'{role}.bin', role, workspace))
    return data


def read_timing(path, role, workspace):
    """欄位定義取自被測版本自己的 timing.py，兩個版本的欄位可以不同。"""
    if workspace not in timing_modules:
        source = f'{WS[workspace]}/src/ros2_pqc_crypto/ros2_pqc_crypto/timing.py'
        spec = importlib.util.spec_from_file_location(f'timing_{workspace}', source)
        timing_modules[workspace] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(timing_modules[workspace])
    timing = timing_modules[workspace]
    fields = timing.SIGNER_FIELDS if role == 'signer' else timing.VERIFIER_FIELDS
    dtype = np.dtype([(f, '<f8' if f == 'tag' else '<u8' if f == 'sequence' else '<i8') for f in fields])
    rows = np.fromfile(path, dtype)
    rows = rows[rows['count'] == 1]
    return {f'{role}_{f}': rows[f] for f in fields if f != 'count'}


def run_stable(name, count):
    return launch(name, new_dir(), warm=WARM, count=count, start='matched')


def new_dir():
    """每次啟動一個新的空目錄。不遞迴刪除（專案規則），容器結束時由 tmpfs 釋放。"""
    return Path(tempfile.mkdtemp(prefix='p3-', dir='/dev/shm'))


def run_cold(name, starts):
    """starts 次冷啟動，每次 WARM 筆，加上 start 欄位後串接。"""
    parts = {}
    for i in range(starts):
        data = launch(name, new_dir(), warm=WARM, count=0, start='matched')
        for key, value in data.items():
            value = np.atleast_1d(value)
            parts.setdefault(key, []).append(value)
            if value.ndim == 1:
                parts.setdefault(key + '@start', []).append(np.full(len(value), i, np.int16))
    return {k: np.concatenate(v) for k, v in parts.items()}


def run_floor():
    binary = '/tmp/p3-floor'
    subprocess.run(['gcc', '-O2', '-o', binary, str(HERE / 'floor.c')], check=True)
    out = {}
    for key, args in (('sleep_late', ['sleep', '10000', '10000000']), ('spin_gap', ['spin', '30'])):
        text = subprocess.run([binary, *args], check=True, capture_output=True, text=True).stdout
        out[key] = np.array(text.split(), np.int64)
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('out', type=Path)
    parser.add_argument('--blocks', type=int, default=5)
    parser.add_argument('--count', type=int, default=10000)
    parser.add_argument('--starts', type=int, default=100)
    parser.add_argument('names', nargs='*')
    args = parser.parse_intermixed_args()
    args.out.mkdir(parents=True, exist_ok=True)
    names = [n for item in (args.names or GROUPS) for n in GROUPS.get(item, [item])]
    for block in range(args.blocks):
        order = names[:]
        random.Random(20261223 + block).shuffle(order)
        for position, name in enumerate(order):
            target = args.out / f'{name}.{block}.npz'
            if target.exists():
                continue
            if shutil.disk_usage('/dev/shm').free < 200_000_000:
                raise SystemExit('/dev/shm 不足 200 MB；請換一個新容器，再以同一命令續跑')
            state['sigkill'] = 0
            began, load = time.time(), os.getloadavg()[0]
            if name == 'floor':
                data = run_floor()
            elif name in COLD:
                data = run_cold(name, args.starts)
            else:
                data = run_stable(name, args.count)
            data.update(meta_began=began, meta_position=position, meta_load=load, meta_sigkill=state['sigkill'])
            partial = target.with_suffix('.partial.npz')
            np.savez_compressed(partial, **data)
            os.replace(partial, target)
            print(f'{time.strftime("%H:%M:%S")} {name}.{block} {time.time() - began:.0f}s sigkill={state["sigkill"]}', flush=True)
    print('MATRIX DONE', flush=True)


if __name__ == '__main__':
    main()
