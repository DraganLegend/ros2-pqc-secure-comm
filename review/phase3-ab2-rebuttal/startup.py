"""容器內執行：單獨啟動一個節點，量 spawn → 進入 main → 就緒。用法：startup.py prepare | run <次數> <輸出>
B_nolog：1ded93d 拿掉啟動時新增的 info 日誌與權限檢查；pyc：先讓 Python 快取位元組碼（量測架不快取）。"""
import json, os, random, re, signal, subprocess, sys, time
from pathlib import Path
ARMS = ['A', 'C', 'B', 'B_nolog', 'B_nolog_all']
def node(ws, r): return Path(ws) / f'src/ros2_pqc_{r}/ros2_pqc_{r}/{r}_node.py'
def rep(s, a, b): assert s.count(a) == 1, (a, s.count(a)); return s.replace(a, b)
if sys.argv[1] == 'prepare':
    for a in ARMS:
        for r in ('verifier', 'signer'):
            p = node(f'/ws_{a}', r); s = p.read_text()
            s = rep(s, 'def main(args=None) -> None:\n', "def main(args=None) -> None:\n    print('MAIN', time.perf_counter_ns(), flush=True)\n")
            s = rep(s, f"        super().__init__('ros2_pqc_{r}')\n", f"        super().__init__('ros2_pqc_{r}')\n        print('NODE', time.perf_counter_ns(), flush=True)\n")
            s = rep(s, f'        attach_{r}_timing(self)\n', f"        attach_{r}_timing(self)\n        print('READY', time.perf_counter_ns(), flush=True)\n")
            if a.startswith('B_nolog'):
                if r == 'signer': s = rep(s, "        self.get_logger().info('Private key loaded.')\n", '')
                else: s = rep(s, "            self.get_logger().info('Trust store loaded.')\n", '            pass\n')
            if a == 'B_nolog_all':
                if r == 'signer': s = rep(s, '        if warning:\n', '        if False:\n')
                else: s = rep(s, '            for warning in self._trust_store.permission_warnings():\n', '            for warning in ():\n')
            p.write_text(s)
    sys.exit()
n, out = int(sys.argv[2]), Path(sys.argv[3]); R = random.Random(1); rows = []; envs = {}
for a in ARMS:
    t = subprocess.run(['bash', '-c', f'source /opt/ros/humble/setup.bash && source /ws_{a}/install/setup.bash && env -0'], check=True, capture_output=True).stdout.decode()
    envs[a] = dict(x.split('=', 1) for x in t.split('\0') if '=' in x)
def go(a, r, pyc, i):
    env = {**envs[a], 'ROS_DOMAIN_ID': str(i % 90 + 1)}; env.pop('PYTHONDONTWRITEBYTECODE', None)
    if pyc: env['PYTHONPYCACHEPREFIX'] = '/tmp/pyc'
    else: env['PYTHONDONTWRITEBYTECODE'] = '1'
    p = {'signer': 'private_key_path:=/keys/signer/mldsa44_private.key', 'verifier': 'trust_store_path:=/keys/trust/trust_store.yaml'}[r]
    t0 = time.perf_counter_ns(); q = subprocess.Popen([f'/ws_{a}/install/ros2_pqc_{r}/lib/ros2_pqc_{r}/{r}_node', '--ros-args', '-p', p], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    m, lines = {}, []
    for l in q.stdout:
        lines.append(l)
        if x := re.match(r'(MAIN|NODE|READY) (\d+)', l): m[x[1]] = (int(x[2]) - t0) / 1e6
        if 'READY' in m: break
    q.kill(); q.wait(); return m, lines
for pyc in (0, 1):
    for i in range(-1, n):
        k = [(a, r) for a in ARMS for r in ('signer', 'verifier')]; R.shuffle(k)
        for a, r in k:
            m, lines = go(a, r, pyc, i + 1)
            if i >= 0: rows.append([pyc, a, r, i, m['MAIN'], m['NODE'], m['READY']])
            elif not pyc: print(a, r, [l.strip()[:150] for l in lines if '[' in l], flush=True)
out.write_text(json.dumps(rows)); print('DONE')
