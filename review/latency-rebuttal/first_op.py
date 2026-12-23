"""不經 ROS：每次用全新程序量第一次與之後的 ML-DSA-44 簽章、驗章（LAT-08、LAT-09）。"""
import subprocess, sys
C = '''
import warnings; warnings.filterwarnings('ignore')
import time, oqs
from ros2_pqc_crypto.oqs_backend import OqsMlDsa44Backend
K='/ros2_ws/src/keys'; b=OqsMlDsa44Backend(); sk=open(K+'/signer/mldsa44_private.key','rb').read(); pk=open(K+'/trust/demo_source_mldsa44_pub.key','rb').read()
t=time.perf_counter; S=[];V=[]
for i in range(50):
    d=bytes([i])*32; a=t(); s=b.sign(sk,d); c=t(); assert b.verify(pk,d,s); e=t(); S.append((c-a)*1e3); V.append((e-c)*1e3)
print(S[0],sorted(S[1:])[24],V[0],sorted(V[1:])[24])'''
R = [list(map(float, subprocess.run([sys.executable, '-c', C], capture_output=True, text=True).stdout.split()[-4:])) for _ in range(30)]
for i, n in enumerate(['sign 首次', 'sign 其後中位', 'verify 首次', 'verify 其後中位']): v = sorted(r[i] for r in R); print(f'{n}: 30 個程序 中位 {v[15]:.3f} 最大 {v[-1]:.3f} ms')
