"""Temporary: finds out why odometry arrives with gaps on some machines. Will be removed."""
import json, os, subprocess, sys, time
sys.path.insert(0, '/opt/ai_gate_test')
from bypass import Base, end, RUN
CODE = '''
import sys,time,json,rclpy,os
from nav_msgs.msg import Odometry
from rclpy.qos import qos_profile_sensor_data
rclpy.init(); n=rclpy.create_node("diag"); t=[]; st=[]
def cb(m): t.append(time.monotonic()); st.append(m.header.stamp.sec+m.header.stamp.nanosec*1e-9)
n.create_subscription(Odometry,"/odom",cb,qos_profile_sensor_data)
e=time.monotonic()+8
while time.monotonic()<e: rclpy.spin_once(n,timeout_sec=0.05)
g=lambda a: round(max((y-x for x,y in zip(a,a[1:])),default=-1),3)
print(json.dumps(dict(n=len(t),recv_gap=g(t),send_gap=g(st)))); sys.stdout.flush(); os._exit(0)
'''
TIMER = '''
import time,rclpy,os,sys
rclpy.init(); n=rclpy.create_node("t"); t=[]
n.create_timer(0.02,lambda: t.append(time.monotonic()))
e=time.monotonic()+5
while time.monotonic()<e: rclpy.spin_once(n,timeout_sec=0.05)
print("timer only", len(t), round(max(y-x for x,y in zip(t,t[1:])),3)); sys.stdout.flush(); os._exit(0)
'''
def sh(c): print(subprocess.run(c, shell=True, capture_output=True, text=True).stdout, flush=True)
def go(label, role):
    b = Base(role=role, domain='0' if role == 'robot' else '1', timeout=0.5)
    pid = subprocess.run(['pgrep', '-f', 'python3 .*sim_base.py'], capture_output=True, text=True).stdout.split()
    r = subprocess.run([RUN, role, 'env', 'ROS_DOMAIN_ID=' + ('0' if role == 'robot' else '1'), 'python3', '-c', CODE], capture_output=True, text=True)
    print(label, r.stdout.strip(), r.stderr.strip()[-200:] if not r.stdout else '', flush=True)
    for p in pid: sh(f"top -H -b -n1 -d1 -p {p} | sed -n '7,12p'; grep ctxt /proc/{p}/status")
    end(b.p); time.sleep(1)
sh('ip -br addr; ip maddr show | head -30; nproc; uptime; sysctl net.core.rmem_max net.core.wmem_max net.core.rmem_default; ls -l /dev/shm; nstat -az UdpRcvbufErrors UdpSndbufErrors UdpInErrors')
print(subprocess.run([RUN, 'open', 'python3', '-c', TIMER], capture_output=True, text=True).stdout)
for i in range(3): go('secure', 'robot')
for i in range(3): go('open', 'open')
sh('nstat -az UdpRcvbufErrors UdpSndbufErrors UdpInErrors')
sh('ip link set docker0 down; ip -br addr')
for i in range(3): go('secure, docker0 down', 'robot')
