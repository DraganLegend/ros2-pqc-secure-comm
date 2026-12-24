#!/usr/bin/env python3
"""閒置的節點 收到 SIGTERM 後是否結束。用法：sigterm.py <keys_dir> <次數> [signer|verifier]"""
import os
import signal
import subprocess
import sys
import time

KEYS, N = sys.argv[1], int(sys.argv[2])
KIND = sys.argv[3] if len(sys.argv) > 3 else 'signer'
PARAM = {'signer': f'private_key_path:={KEYS}/signer/mldsa44_private.key',
         'verifier': f'trust_store_path:={KEYS}/trust/trust_store.yaml'}[KIND]
hang, took, codes = [], [], set()
for i in range(N):
    p = subprocess.Popen([f'/ros2_ws/install/ros2_pqc_{KIND}/lib/ros2_pqc_{KIND}/{KIND}_node', '--ros-args', '-p',
                          PARAM], stderr=subprocess.PIPE, text=True,
                         env={**os.environ, 'PYTHONFAULTHANDLER': '1'})
    time.sleep(1.2)
    t = time.monotonic()
    p.send_signal(signal.SIGTERM)
    try:
        p.communicate(timeout=3)
        took.append(time.monotonic() - t)
        codes.add(p.returncode)
    except subprocess.TimeoutExpired:
        hang.append(i)
        p.send_signal(signal.SIGABRT)                      # faulthandler 會印出各執行緒的堆疊
        print(f'第 {i} 次卡住：', *p.communicate()[1].splitlines()[-25:], sep='\n    ')
print(f'閒置 {KIND} SIGTERM：3 s 內未結束 {len(hang)}/{N}；超過 0.5 s 才結束 {sum(x > .5 for x in took)}；'
      f'最久 {max(took):.2f} s；結束碼 {codes}', flush=True)
os._exit(0)
