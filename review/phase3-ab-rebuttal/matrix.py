"""容器內執行，沿用對方未修改的 run_matrix.launch 與 runner.py。用法：matrix.py <輸出目錄> cold|tick|stall [次數]"""
import json, os, re, signal, subprocess, sys, threading, time
from pathlib import Path
import numpy as np
sys.path.insert(0, '/p3'); import run_matrix as m
out, mode = Path(sys.argv[1]), sys.argv[2]; n = int(sys.argv[3]); out.mkdir(parents=True, exist_ok=True)
ARMS = {'cold': ['A', 'A_wait', 'B', 'B_nowait', 'B_wait200'], 'tick': ['B_tick', 'B_notick'], 'stall': ['A', 'B']}[mode]
for a in ARMS: m.WS[a] = f'/ws_{a}'; m.OVERHEAD[a] = (a, False)
m.KEYS = '/keys'
def go(arm, name, **kw):
    if (out / f'{name}.npz').exists(): return
    work = m.new_dir(); d = m.launch(arm, work, **kw); log = (work / 'log.txt').read_text()
    for r in ('signer', 'verifier'): d[f'ready_{r}'] = int(re.search(rf'READY {r} (\d+)', log)[1])
    t = re.search(r'TICKS (\[.*\])', log); d['ticks'] = np.array(json.loads(t[1].replace('(', '[').replace(')', ']')) if t else [])
    d['drops'] = log.count('Dropping raw command'); d['meta_sigkill'] = m.state['sigkill']; m.state['sigkill'] = 0
    np.savez_compressed(out / f'{name}.partial.npz', **d); os.replace(out / f'{name}.partial.npz', out / f'{name}.npz'); return d
for i in range(n):
    if mode == 'stall':
        for rate, count, pause in ((100, 500, 1.5), (10, 100, 1.5)):
            real = m.base_env
            for arm in ARMS if i % 2 == 0 else ARMS[::-1]:
                m.STABLE[f'{arm}'] = None
                def freeze(done):
                    # 等 signer 行程出現後再過 8 秒（已配對且過了暖機），停住 pause 秒
                    while subprocess.run(['pgrep', '-f', 'lib/ros2_pqc_signer/signer_node'], capture_output=True).returncode: time.sleep(.05)
                    if done.wait(8 if rate == 10 else 5): return
                    pid = int(subprocess.run(['pgrep', '-f', 'lib/ros2_pqc_signer/signer_node'], capture_output=True, text=True).stdout.split()[0])
                    os.kill(pid, signal.SIGSTOP); time.sleep(pause); os.kill(pid, signal.SIGCONT)
                done = threading.Event(); t = threading.Thread(target=freeze, args=(done,)); t.start()
                # OVERHEAD 條件不吃額外環境變數，所以用暫時的 runner 頻率：改 launch 內 env 的來源
                Popen = subprocess.Popen
                def patched(cmd, *a, env=None, **k):
                    if env: env = {**env, 'R_RATE': str(rate), 'FASTDDS_BUILTIN_TRANSPORTS': 'UDPv4'}  # 停住行程會卡住共享記憶體傳輸
                    return Popen(cmd, *a, env=env, **k)
                m.subprocess.Popen = patched
                try: d = go(arm, f'{arm}.{rate}hz.{i}', warm=20, count=count, start='matched')
                finally: m.subprocess.Popen = Popen; done.set(); t.join()
                if d: print(arm, rate, i, 'lost', int((d['runner_verified'] == 0).sum()), 'drops', d['drops'], flush=True)
    else:
        k = i % len(ARMS); order = ARMS[k:] + ARMS[:k]
        for arm in order if (i // len(ARMS)) % 2 == 0 else order[::-1]:
            go(arm, f'{arm}.{i:03d}', warm=100, count=2000 if mode == 'tick' else 0, start='matched' if mode == 'tick' else 'product')
        if mode == 'tick' or i % 10 == 9: print(time.strftime('%H:%M:%S'), mode, i, flush=True)
print('DONE', mode, flush=True)
