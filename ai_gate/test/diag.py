"""Temporary: how fast does the interlock itself stop the base, and is it starved? Will be removed."""
import os, signal, subprocess, sys, time
sys.path.insert(0, '/opt/ai_gate_test')
from bypass import *
base = Base(timeout=0.5)
open_gate(base)
pid = sh('systemctl', 'show', '-P', 'MainPID', 'ai-gate-lock.service').stdout.strip()
sim = sh('pgrep', '-f', 'python3 .*sim_base.py').stdout.split()[0]
def cpu(p):
    f = open(f'/proc/{p}/stat').read().rsplit(')', 1)[1].split()
    return (int(f[11]) + int(f[12])) / os.sysconf('SC_CLK_TCK')
def sample(p, s=2):
    a = cpu(p); time.sleep(s); return round((cpu(p) - a) / s, 2)
base.ask('timeout 0')
for i in range(10):
    base.ask('reset')
    p = spawn(*attack(way='ws', action='drive', argument='/agent/cmd_vel:slow:60'))
    for _ in range(200):
        if base.ask('state')['path'] > 0.1: break
        time.sleep(0.05)
    a, b = sample(pid), sample(sim, 1)
    n0 = base.ask('state')['commands']; time.sleep(2); n1 = base.ask('state')['commands']
    for q in sh('pgrep', '-f', 'attack.py ws').stdout.split(): os.kill(int(q), signal.SIGKILL)
    print(f'{i}: stopped after {base.still_after(6)} s; interlock cpu {a}, simulated base cpu {b}, commands/s {(n1 - n0) / 2}', flush=True)
    end(p)
