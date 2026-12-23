#!/usr/bin/env python3
"""閒置的 signer 收到 SIGTERM 後是否結束。用法：sigterm.py <keys_dir> <次數>"""
import os
import signal
import subprocess
import sys
import time

KEYS, N = sys.argv[1], int(sys.argv[2])
hang = []
for i in range(N):
    p = subprocess.Popen(['/ros2_ws/install/ros2_pqc_signer/lib/ros2_pqc_signer/signer_node', '--ros-args', '-p',
                          f'private_key_path:={KEYS}/signer/mldsa44_private.key'], stderr=subprocess.PIPE, text=True,
                         env={**os.environ, 'PYTHONFAULTHANDLER': '1'})
    time.sleep(1.2)
    p.send_signal(signal.SIGTERM)
    try:
        p.wait(3)
    except subprocess.TimeoutExpired:
        hang.append(i)
        p.send_signal(signal.SIGABRT)                      # faulthandler 會印出各執行緒的堆疊
        print(f'第 {i} 次卡住：', *p.communicate()[1].splitlines()[-25:], sep='\n    ')
print(f'閒置 signer SIGTERM：3 s 內未結束 {len(hang)}/{N}', flush=True)
os._exit(0)
