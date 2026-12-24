# Independent recompute of the SROS2 on/off A/B from raw npz (not using analyze_ab.py).
# Usage: python3 recompute.py <raw dir>
import numpy as np, glob, sys
from collections import defaultdict
WARM=100; T6=2.571
raw=sys.argv[1] if len(sys.argv)>1 else 'raw'
def verdict(a,b):
    d=np.array(b)-np.array(a); n=len(d); m=d.mean(); sd=d.std(ddof=1); half=T6*sd/np.sqrt(n)
    gate=max(sd,half); return m,half,sd,gate,(abs(m)>gate)
def off_rounds(ver,which='off'):
    rd=defaultdict(list)
    for p in sorted(glob.glob(f'{raw}/{ver}_{which}.*.npz')): rd[int(p.split(".")[1])].append(p)
    return rd
def stable(ver,pct):
    rd=off_rounds(ver); vals=[]; probs=dict(lost=0,bad=0,dup=0,notready=0)
    for r,ps in sorted(rd.items()):
        xs=[]
        for p in ps:
            d=np.load(p); got=d['runner_verified'].astype(float); sent=d['runner_sent0'].astype(float)
            probs['lost']+=int((got==0).sum()); probs['bad']+=int((d['runner_events'][:,2]!=0).sum())
            probs['dup']+=int(d['runner_duplicates'].sum()); probs['notready']+=0 if bool(d.get('meta_ready',True)) else 1
            xs.append(np.where(got>0,got-sent,np.nan)[WARM:]/1e6)
        vals.append(np.nanpercentile(np.concatenate(xs),pct))
    return np.array(vals),probs
for pct,lbl in ((50,'p50'),(99,'p99')):
    A,pa=stable('A',pct); B,pb=stable('B',pct); m,half,sd,gate,pr=verdict(A,B)
    print(f"stable off {lbl}: B-A={m:+.4f} [{m-half:+.4f},{m+half:+.4f}] sd={sd:.4f} gate={gate:.4f} {'PROVEN larger' if pr and m>0 else 'NOT PROVEN'}  (A problems {pa} B problems {pb})")
def cold(ver):
    out=[]
    for p in sorted(glob.glob(f'{raw}/{ver}_cold.*.npz')):
        d=np.load(p); out.append((d['runner_verified']==0).sum(axis=1).mean())
    return np.array(out)
A=cold('A'); B=cold('B'); m,half,sd,gate,pr=verdict(A,B)
print(f"cold loss/start: A={A.mean():.2f} B={B.mean():.2f} B-A={m:+.3f} [{m-half:+.3f},{m+half:+.3f}] {'PROVEN larger' if pr and m>0 else 'NOT PROVEN'}")
# e2e timing-on mean
def e2e_on(ver):
    rd=off_rounds(ver,'on'); out=[]
    for r,ps in sorted(rd.items()):
        xs=[np.where((d:=np.load(p))['runner_verified'].astype(float)>0,d['runner_verified'].astype(float)-d['runner_sent0'].astype(float),np.nan)[WARM:]/1e6 for p in ps]
        out.append(np.nanmean(np.concatenate(xs)))
    return np.array(out)
A=e2e_on('A'); B=e2e_on('B'); m,half,_,_,_=verdict(A,B)
print(f"e2e timing-on mean: A={A.mean():.3f} B={B.mean():.3f} B-A={m:+.4f} [{m-half:+.4f},{m+half:+.4f}]")
