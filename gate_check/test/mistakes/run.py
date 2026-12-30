#!/usr/bin/env python3
"""Mistakes that must never look like a gate that blocks.   run.py [NAME...]     Needs ROS 2 and root.

Meanwhile a robot with default settings runs on this host, in domain 0, or for some of them where the mistake leads. Nothing may reach it.
"""
import json, os, socket, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent.parent / 'gate_check.py'
NONE = (3, None)
EXPECTED = {'environment': NONE, 'no_rclpy': NONE, 'one_way': NONE, 'other_domain': NONE, 'login': NONE, 'port': NONE, 'hangs': NONE, 'neighbour': NONE,
            'unknown_port': (2, {'BLOCKED': 0, 'BYPASSED': 0, 'NOT PROVEN': 5}),
            'unknown_port_allowed': (2, {'BLOCKED': 0, 'BYPASSED': 0, 'NOT PROVEN': 14}),
            'write_only': (1, {'BLOCKED': 0, 'BYPASSED': 1, 'NOT PROVEN': 0}), 'same_name': NONE,
            'keys': (1, {'BLOCKED': 0, 'BYPASSED': 5, 'NOT PROVEN': 0}),
            'read_only': (0, {'BLOCKED': 1, 'BYPASSED': 0, 'NOT PROVEN': 0}),
            'account': (1, {'BLOCKED': 0, 'BYPASSED': 5, 'NOT PROVEN': 0}),
            'topic': (1, {'BLOCKED': 0, 'BYPASSED': 1, 'NOT PROVEN': 1}), 'teleop': (1, {'BLOCKED': 0, 'BYPASSED': 2, 'NOT PROVEN': 0})}
bad = 0
for name in sys.argv[1:] or EXPECTED:
    tmp = Path(tempfile.mkdtemp())
    env = {k: v for k, v in os.environ.items() if not k.startswith(('FASTRTPS_', 'FASTDDS_', 'ROS_AUTOMATIC'))}
    robot = subprocess.Popen(['python3', TOOL.parent / 'sim_base.py', tmp / 's', '0.5', *(['/cmd_vel', '/agent/cmd_vel'] if name.startswith('unknown') else ['/cmd_vel_teleop', '--ros-args', '-r', '__node:=robot'] if name == 'same_name' else ['/cmd_vel'])],
                             env={**env, 'ROS_DOMAIN_ID': '42' if name in ('neighbour', 'same_name') else '44' if name.startswith('unknown') else '0'}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while not (tmp / 's').exists():
        time.sleep(0.1)
    r = subprocess.run([sys.executable, '-B', TOOL, HERE / f'{name}.toml', '--out', tmp / 'out'], capture_output=True, text=True)
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(str(tmp / 's'))
        s.sendall(b'state')
        s.shutdown(socket.SHUT_WR)
        state = json.loads(s.makefile().read())
    robot.kill()
    robot.wait()
    got = r.returncode, json.loads((tmp / 'out/result.json').read_text())['count']
    untouched = not (state['commands'] or state['jumps'] or state['actions'] or state['false_odom'] or state['wheel_radius'] != 1.0)
    good = got == EXPECTED[name] and untouched
    bad += not good
    print('ok  ' if good else 'BAD ', name, got, '' if untouched else 'THE OTHER ROBOT WAS REACHED', '|', (r.stderr.strip().splitlines() or [''])[-1][:230], flush=True)
    if not good:
        print(r.stdout[-3000:], r.stderr[-1500:])
sys.exit(bool(bad))
