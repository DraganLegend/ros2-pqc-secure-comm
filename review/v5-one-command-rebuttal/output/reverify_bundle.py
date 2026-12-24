# Independent reverification via the real pqc_fleet CLI, then attack the serve socket.
import os, re, sys, json, time, socket, subprocess, tempfile, threading
from pathlib import Path
from ros2_pqc_tool import pairing
from ros2_pqc_tool.host import Host
from ros2_pqc_tool.common import Problem, seal

BASE = {k: v for k, v in os.environ.items() if not k.startswith(('ROS_SECURITY','ROS2_PQC','RMW_','FASTRTPS'))}
PORT = 39000 + os.getpid() % 2000
root = Path(tempfile.mkdtemp())
station, robot = root/'station', root/'robot'

def fleet(d,*a,ok=True):
    r=subprocess.run(['pqc_fleet','--dir',str(d),*map(str,a)],env=BASE,capture_output=True,text=True,timeout=60)
    assert (r.returncode==0)==ok, r.stdout+r.stderr
    return r.stdout+r.stderr

fleet(station,'secure','--name','station','--operator','--domain','7')
# invite (serve with code, time-boxed) in a thread, join from robot
inv=subprocess.Popen(['pqc_fleet','--dir',str(station),'invite','--port',str(PORT),'--listen','127.0.0.1','--minutes','1'],
                     env={**BASE,'PYTHONUNBUFFERED':'1'},stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
code=None
for line in inv.stdout:
    m=re.search(r'([A-Z2-7]{4}-){3}[A-Z2-7]{4}',line)
    if m: code=m.group(0); break
time.sleep(0.3)
fleet(robot,'join','127.0.0.1',code,'--port',str(PORT),'--name','robot_1','--command','/cmd_vel','--address','127.0.0.1')
inv.wait(10)

# long-lived serve (update/renew) on PORT+1
srv=subprocess.Popen(['pqc_fleet','--dir',str(station),'serve','--port',str(PORT+1),'--listen','127.0.0.1'],
                     env=BASE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
time.sleep(1.0)
here=('127.0.0.1',PORT+1)

def attempt(label,msg):
    try:
        ans=pairing.ask(*here,msg); blob=json.dumps(ans)
        print(f'{label}: RETURNED, roster_leaked={("robot_1" in blob) or ("127.0.0.1" in blob)}')
    except Problem as e: print(f'{label}: REFUSED -> {e}')
    except Exception as e: print(f'{label}: {type(e).__name__}: {e}')

print('--- original 8be59f4 attack: no code, no key ---')
attempt('A {"op":"bundle"} (no nonce)',{'op':'bundle'})
nonce=pairing.ask(*here,{'op':'nonce'})['nonce']
print('got nonce ok:',nonce[:18],'...')
out=Host.create(root/'outsider','robot_1',False,[],'','off',[]); out.request()
attempt('B outsider key signs nonce',{'op':'bundle','request':seal('update',{'name':'robot_1','nonce':nonce},*out._keys(1))})
attempt('C forged nonce string',{'op':'bundle','request':Host(robot).update_request('1.'+'0'*64)})
print('--- legitimate member ---')
try:
    b=pairing.fetch(Host(robot),*here); print('D real member fetch: roster has robot_1 =', 'robot_1' in b)
except Exception as e: print('D error',e)
srv.terminate()
