#!/usr/bin/env python3
"""N-01 的機制：context 已關閉，但 executor 沒被喚醒。只關閉底層 handle、不觸發 guard condition，看多久會離開。
用法：lostwake.py <keys_dir>"""
import os
import sys
import threading
import time

import rclpy

KEYS = sys.argv[1]
if len(sys.argv) > 2:
    from ros2_pqc_signer import signer_node as sn
    from ros2_pqc_verifier import verifier_node as vn
    delay = float(sys.argv[3])

    def closer():
        time.sleep(delay)
        print(f'\n{time.monotonic():.3f}', flush=True)
        h = rclpy.get_default_context().handle
        with h:
            h.shutdown()
    threading.Thread(target=closer, daemon=True).start()
    sys.argv = ['x', '--ros-args', '-p', f'private_key_path:={KEYS}/signer/mldsa44_private.key', '-p',
                f'trust_store_path:={KEYS}/trust/trust_store.yaml', '--log-level', 'fatal']
    {'signer': sn, 'verifier': vn}[os.environ['KIND']].main(sys.argv)
    print(f'\n{time.monotonic():.3f}', flush=True)
    os._exit(0)
import subprocess
for kind in ('signer', 'verifier'):
    ps = [subprocess.Popen([sys.executable, __file__, KEYS, 'x', str(4 + i * .15)], env={**os.environ, 'KIND': kind},
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(8)]
    r = []
    end = time.monotonic() + 14
    for p in ps:
        try:
            o, e = p.communicate(timeout=max(.1, end - time.monotonic()))
            x = [float(a) for a in o.split() if a.replace('.', '').isdigit() and '.' in a and a.count('.') == 1]
            last = [ln for ln in e.splitlines() if 'Exception' in ln][-1:]
            r.append(round(x[1] - x[0], 2) if len(x) == 2 else f'結束碼 {p.returncode} {last}')
        except subprocess.TimeoutExpired:
            p.kill()
            r.append('>8 s 未結束' if p.communicate()[0].strip() else '沒有觸發')
    print(f'{kind}：關閉後離開 spin 的秒數 {r}', flush=True)
