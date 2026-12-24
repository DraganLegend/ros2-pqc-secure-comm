import math, sys
from pathlib import Path
import numpy as np
root=Path(sys.argv[1]); R=5; QS={'p50':50,'p95':95,'p99':99}
T95={1:12.706,2:4.303,3:3.182,4:2.776,5:2.571,6:2.447,7:2.365,8:2.306,9:2.262}
def series(name, method):
    out={k:[] for k in QS}; loss=0; cnt=[]
    for r in range(R):
        p=root/f'{name}.{r}.txt'
        a=np.array([int(l.split()[1]) for l in p.read_text().splitlines() if len(l.split())>=2])
        g=np.sort(a[a>=0]); loss+=len(a)-len(g); cnt.append(len(a))
        for k,q in QS.items():
            if method=='linear': out[k].append(float(np.percentile(g,q))/1000)
            else:
                i=min(len(g)-1, math.ceil(q/100*len(g))-1); out[k].append(float(g[i])/1000)
    return out,loss,cnt
def ci(d):
    n=len(d); m=sum(d)/n
    sd=(sum((x-m)**2 for x in d)/(n-1))**0.5; half=T95[n-1]*sd/math.sqrt(n)
    return m,m-half,m+half
for method in ('linear','nearest'):
    print(f'\n===== method={method} =====')
    S={}; 
    for name in ('plain','secured','shim','command'):
        S[name],loss,cnt=series(name,method)
        print(f'{name:8} loss={loss} counts={cnt} p50/round={[round(x) for x in S[name]["p50"]]}')
    for a,b in (('plain','secured'),('secured','shim'),('plain','command')):
        print(f'  -- {a} -> {b} (diff b-a, us) --')
        for k in QS:
            d=[bb-aa for aa,bb in zip(S[a][k],S[b][k])]
            m,lo,hi=ci(d)
            print(f'     {k}: {m:+.0f} [{lo:+.0f}, {hi:+.0f}]')
