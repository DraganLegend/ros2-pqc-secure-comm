"""T6：benchmark 的 sequence 與 signer 的 sequence 是否對齊。bench 把自己的序號放在 linear.x。"""
import subprocess, os, signal
import rclpy
from common import *
rclpy.init(); n = rclpy.create_node('t6')
got = []
n.create_subscription(SignedTwist, '/cmd_vel/signed', lambda m: got.append((int(m.command.linear.x), m.sequence)), qos())
csvp = f"/tmp/t6_{os.environ['ROS_DOMAIN_ID']}.csv"
p = subprocess.Popen(['ros2', 'launch', 'ros2_pqc_bringup', 'bench_app_sig.launch.py', f'keys_dir:={KEYS}', 'count:=40',
                      f'output_csv:={csvp}'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
wait_until(n, lambda: p.poll() is not None, 12)
ended = p.poll() is not None
if not ended: p.send_signal(signal.SIGINT); p.wait(timeout=15)
rows = [l.split(',')[2] for l in open(csvp).read().splitlines()[1:]]
print(f"RESULT | 自行結束={ended} csv_rows={len(rows)}/40 缺={sorted(set(range(40))-set(map(int,rows)))} "
      f"signed 數={len(got)} (bench序號-signer序號) 集合={sorted({a-b for a,b in got})}")
