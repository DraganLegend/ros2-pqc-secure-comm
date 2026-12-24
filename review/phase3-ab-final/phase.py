"""用法：phase.py <raw>...。看完結果後才寫：找出每秒固定一筆變慢的段落（前後各 10 秒都比中位數多 0.3 ms 以上）。"""
import sys, numpy as np
from pathlib import Path
for R in sys.argv[1:]:
  print(R)
  for f in sorted(Path(R).glob('*_o[nf]*.npz')):
      d=np.load(f); x=((d['runner_verified']-d['runner_sent0'])/1e6)[100:].reshape(20,100)
      a,b=np.median(x[:10],0),np.median(x[10:],0); i=np.median(x,0).argmax()
      e=min(a[i]-np.median(a),b[i]-np.median(b))
      if e>.3:
          s=''
          if '_on' in f.name:
              r=np.arange(100+i,2100,100)
              g={}
              def seg(n,y,t): 
                  t=t.astype(int); o=np.full(2100,np.nan); o[t[t>=0]]=(y/1e6)[t>=0]; o=o[100:].reshape(20,100); return np.nanmedian(o[:,i])-np.nanmedian(o)
              vt,st=d['verifier_tag'],d['signer_tag']
              if len(vt)==2100==len(st):
                  s=' '.join(f'{n} {seg(n,d[q]-d[p],t):+.2f}' for n,p,q,t in [('簽章端進入到發布完','signer_callback_begin','signer_publish_end',st),('驗證端進入到發布','verifier_callback_begin','verifier_publish_begin',vt),('查金鑰','verifier_key_begin','verifier_key_end',vt),('驗章','verifier_verify_begin','verifier_verify_end',vt)])
                  sp=dict(zip(st.astype(int),d['signer_publish_end'])); y=np.array([v-sp[int(t)] for t,v in zip(vt,d['verifier_callback_begin'])]); s+=f' DDS {seg("",y,vt):+.2f}'
              else: s=f'{len(vt)} {len(st)}'
          print(f.name,'相位',i,'兩半較小超出 %.2f'%e,'該相位 p50 %.2f'%np.median(x[:,i]),s)
