"""Unmodified ROS 2 nodes under the protection of pqc_fleet. "Hosts" are separate directories on one machine;
review/one-command/hosts.sh repeats the network parts with separate network namespaces."""
import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

BASE = {k: v for k, v in os.environ.items() if not k.startswith(('ROS_SECURITY', 'ROS2_PQC', 'RMW_', 'FASTRTPS'))}
DOMAIN = 60 + os.getpid() % 40
BASE['ROS_DOMAIN_ID'] = str(DOMAIN)
PORT = 20000 + os.getpid() % 20000

NODE = '''
import sys, time, rclpy
from rclpy.action import ActionClient, ActionServer
from rclpy.node import Node
from geometry_msgs.msg import Twist
from std_msgs.msg import String
from std_srvs.srv import SetBool
from tf2_msgs.action import LookupTransform
role = sys.argv[1]
rclpy.init()
n = Node(role)
say = lambda *a: print(*a, flush=True)
if role == "robot":
    n.create_subscription(Twist, "/cmd_vel", lambda m: say("cmd", m.linear.x), 10)
    n.create_subscription(String, "/chat", lambda m: say("chat", m.data), 10)
    def serve(q, a): a.success, a.message = True, "from robot"; say("service"); return a
    n.create_service(SetBool, "/enable", serve)
    def act(h): h.succeed(); say("action"); return LookupTransform.Result()
    server = ActionServer(n, LookupTransform, "/look", act)
    say("up"); rclpy.spin(n)
elif role == "station":
    cmd, chat = n.create_publisher(Twist, "/cmd_vel", 10), n.create_publisher(String, "/chat", 10)
    client, action = n.create_client(SetBool, "/enable"), ActionClient(n, LookupTransform, "/look")
    say("service seen", client.wait_for_service(15)); say("action seen", action.wait_for_server(15))
    f = client.call_async(SetBool.Request(data=True)); rclpy.spin_until_future_complete(n, f, timeout_sec=10)
    say("answer", f.result() and f.result().message)
    f = action.send_goal_async(LookupTransform.Goal()); rclpy.spin_until_future_complete(n, f, timeout_sec=10)
    say("accepted", f.result() and f.result().accepted)
    x = float(sys.argv[2]) if len(sys.argv) > 2 else 0.25
    while True:
        m = Twist(); m.linear.x = x; cmd.publish(m); chat.publish(String(data="hello")); time.sleep(0.05)
elif role == "seen":
    time.sleep(4); say("seen", sorted(set(n.get_node_names()) - {"seen"}), sorted(t for t, _ in n.get_topic_names_and_types()))
'''


class Proc:
    def __init__(self, command, env):
        self.log = Path(f'/tmp/pqc-fleet-{os.getpid()}-{time.monotonic_ns()}.log')
        with self.log.open('w') as out:
            self.process = subprocess.Popen(list(map(str, command)), env=env, stdout=out, stderr=subprocess.STDOUT)

    def text(self):
        return self.log.read_text()

    def wait(self, pattern, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            found = re.search(pattern, self.text())
            if found:
                return found
            time.sleep(0.05)
        raise AssertionError(f'{pattern!r} did not appear:\n{self.text()[-3000:]}')

    def stop(self):
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


@pytest.fixture
def start():
    running = []

    def run(command, env):
        running.append(Proc(command, env))
        return running[-1]
    yield run
    for p in reversed(running):
        p.stop()


def fleet(root, *args, ok=True):
    done = subprocess.run(['pqc_fleet', '--dir', str(root), *map(str, args)], env=BASE, capture_output=True, text=True, timeout=60)
    assert (done.returncode == 0) == ok, done.stdout + done.stderr
    return done.stdout + done.stderr


def env_of(root):
    return {**BASE, **dict(re.findall(r'^export (\w+)="(.*)"$', (root / 'current/env').read_text(), re.M))}


def node(*args):
    return [sys.executable, '-c', NODE, *args]


def pair(start, authority, root, *args, code=None, ok=True, invite=()):
    invitation = start(['pqc_fleet', '--dir', authority, 'invite', *invite, '--port', PORT, '--listen', '127.0.0.1'], {**BASE, 'PYTHONUNBUFFERED': '1'})
    real = invitation.wait(r'([A-Z2-7]{4}-){3}[A-Z2-7]{4}').group(0)
    time.sleep(0.3)
    text = fleet(root, 'join', '127.0.0.1', code or real, '--port', PORT, *args, ok=ok)
    if ok:
        invitation.process.wait(10)
    return text, invitation


@pytest.fixture
def two(start, tmp_path):
    station, robot = tmp_path / 'station', tmp_path / 'robot'
    fleet(station, 'secure', '--name', 'station', '--operator', '--domain', DOMAIN)
    pair(start, station, robot, '--name', 'robot_1', '--command', '/cmd_vel', '--address', '127.0.0.1')
    return station, robot


def test_not_set_up_means_no_node(start, tmp_path):
    hook = 'unset ROS_SECURITY_ENABLE; . "$(ros2 pkg prefix ros2_pqc_tool)/share/ros2_pqc_tool/environment/secure_default.sh"; exec "$@"'
    for name in ('rmw_fastrtps_cpp', 'rmw_pqc_cpp'):
        env = {**BASE, 'ROS2_PQC_DIR': str(tmp_path / 'none'), 'RMW_IMPLEMENTATION': name}
        p = start(['bash', '-c', hook, '-', *node('robot')], env)
        assert p.process.wait(20) != 0
        assert 'up' not in p.text().splitlines()
    p = start(node('robot'), {**BASE, 'RMW_IMPLEMENTATION': 'rmw_pqc_cpp'})  # not even the hook
    assert p.process.wait(20) != 0
    assert 'pqc_fleet secure' in p.text()


def test_everything_works_and_commands_are_signed(start, two):
    station, robot = two
    r = start(node('robot'), env_of(robot))
    r.wait('up')
    s = start(node('station'), env_of(station))
    for line in ('service seen True', 'action seen True', 'answer from robot', 'accepted True'):
        s.wait(line)
    for line in ('cmd 0.25', 'chat hello', 'service', 'action'):
        r.wait(line)
    r.wait('session with station established')
    count = r.text().count('cmd 0.25')
    time.sleep(2)
    assert r.text().count('cmd 0.25') - count >= 36  # 20 Hz


def test_outsider_sees_and_changes_nothing(start, two, tmp_path):
    station, robot = two
    plain = {**BASE, 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'}
    # Control: without protection the same outsider sees the node and moves the robot.
    victim = start(node('robot'), plain)
    victim.wait('up')
    start(node('station', '9.0'), plain)
    victim.wait('cmd 9.0', 40)
    seen = start(node('seen'), plain)
    assert "'robot'" in seen.wait('seen .*').group(0)
    victim.stop()

    r = start(node('robot'), env_of(robot))
    r.wait('up')
    start(node('station'), env_of(station))
    r.wait('cmd 0.25')
    start(node('station', '9.0'), plain)
    seen = start(node('seen'), plain)
    line = seen.wait('seen .*').group(0)
    assert "'robot'" not in line
    time.sleep(3)
    assert 'cmd 9.0' not in r.text()
    # The outsider was really there: an unprotected robot next to ours obeys it.
    witness = start(node('robot'), plain)
    witness.wait('cmd 9.0', 40)
    assert 'cmd 9.0' not in r.text()
    # Another fleet has valid credentials, but not ours.
    other = tmp_path / 'other'
    fleet(other, 'secure', '--name', 'station', '--operator', '--domain', DOMAIN)
    start(node('station', '8.0'), {**env_of(other), 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'})
    time.sleep(5)
    assert 'cmd 8.0' not in r.text()


def test_member_without_the_command_channel_cannot_move_the_robot(start, two):
    """A member may publish on /cmd_vel through plain DDS Security. The robot must not take it as a command."""
    station, robot = two
    r = start(node('robot'), env_of(robot))
    r.wait('up')
    start(node('station', '7.0'), {**env_of(station), 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'})
    r.wait('chat hello')  # it is connected
    time.sleep(3)
    assert 'cmd' not in r.text().split()


def test_several_subscribers_on_the_robot(start, two):
    """Recording and echo next to the driver, and one of them takes over when the driver stops."""
    station, robot = two
    first = start(node('robot'), env_of(robot))
    first.wait('up')
    echo = start(['ros2', 'topic', 'echo', '/cmd_vel', 'geometry_msgs/msg/Twist'], {**env_of(robot), 'PYTHONUNBUFFERED': '1'})
    bag = robot / 'bag'
    record = start(['ros2', 'bag', 'record', '-o', bag, '/cmd_vel', '/chat'], env_of(robot))
    start(node('station'), env_of(station))
    first.wait('cmd 0.25')
    echo.wait('x: 0.25')
    record.wait("Subscribed to topic '/cmd_vel'")
    first.stop()
    count = echo.text().count('x: 0.25')
    time.sleep(4)
    assert echo.text().count('x: 0.25') - count >= 40  # 20 Hz, less the time to take over
    record.stop()
    info = subprocess.run(['ros2', 'bag', 'info', bag], env=env_of(robot), capture_output=True, text=True, timeout=30).stdout
    for topic in ('/cmd_vel', '/chat'):
        assert int(re.search(rf'Topic: {topic} .*Count: (\d+)', info).group(1)) > 20, info


def test_command_type_without_channel_is_refused(two):
    script = ('import rclpy; from rclpy.node import Node; from geometry_msgs.msg import Twist; rclpy.init(); '
              'Node("x").create_publisher(Twist, "/other", 1)')
    done = subprocess.run([sys.executable, '-c', script], env=env_of(two[1]), capture_output=True, text=True, timeout=30)
    assert done.returncode != 0 and 'pqc_fleet renew --command /other' in done.stderr


def test_wrong_code_admits_nobody(start, tmp_path):
    station, robot = tmp_path / 'station', tmp_path / 'robot'
    fleet(station, 'secure', '--name', 'station', '--operator')
    text, invitation = pair(start, station, robot, '--name', 'robot_1', code='AAAA-AAAA-AAAA-AAAA', ok=False)
    assert 'wrong code' in text
    assert not (robot / 'current').exists()
    assert invitation.process.poll() is None
    assert list(json.loads((station / 'authority/fleet.json').read_text())['members']) == ['station']


def test_false_authority_is_noticed(start, tmp_path):
    """Whoever answers without knowing the code cannot make a host join another fleet."""
    fleet(tmp_path / 'evil', 'secure', '--name', 'station', '--operator')
    script = ('import sys; from pathlib import Path; from ros2_pqc_tool import pairing; from ros2_pqc_tool.authority import Authority\n'
              'pairing.hmac.compare_digest = lambda a, b: True\n'
              'pairing.serve(Authority(Path(sys.argv[1])), "127.0.0.1", int(sys.argv[2]), "AAAA-AAAA-AAAA-AAAA")')
    start([sys.executable, '-c', script, tmp_path / 'evil/authority', PORT], BASE)
    time.sleep(1.5)
    text = fleet(tmp_path / 'robot', 'join', '127.0.0.1', 'BBBB-BBBB-BBBB-BBBB', '--port', PORT, '--name', 'robot_1', ok=False)
    assert 'does not prove knowledge of the code' in text
    assert not (tmp_path / 'robot/current').exists()


def test_changed_or_old_bundle_is_refused(start, two):
    from ros2_pqc_tool.common import Problem
    from ros2_pqc_tool.host import Host
    station, robot = two
    good = (station / 'authority/fleet.bundle').read_text()
    host = Host(robot)
    for field in ('body', 'signatures', 'public_keys'):
        outer = json.loads(good)
        if field == 'body':
            outer['body'] = outer['body'].replace('"operator":true', '"operator":false')
        else:  # one valid signature out of two is not enough
            for i in (0, 1):
                changed = json.loads(good)
                raw = changed[field][i]
                changed[field][i] = ('B' if raw[0] == 'A' else 'A') + raw[1:]
                with pytest.raises(Problem):
                    host.apply(json.dumps(changed))
            continue
        with pytest.raises(Problem):
            host.apply(json.dumps(outer))
    server = start(['pqc_fleet', '--dir', station, 'revoke', 'robot_1'], BASE)
    assert server.process.wait(20) == 0
    fresh = Host(station)
    assert fresh.info['version'] > host.info['version']
    with pytest.raises(Problem, match='older'):
        fresh.apply(good)


def serve(start, station):
    p = start(['pqc_fleet', '--dir', station, 'serve', '--port', PORT, '--listen', '127.0.0.1'], {**BASE, 'PYTHONUNBUFFERED': '1'})
    p.wait('serving')
    time.sleep(0.3)
    return p


def test_revoked_station_is_out(start, tmp_path):
    robot, station = tmp_path / 'robot', tmp_path / 'station'
    fleet(robot, 'secure', '--name', 'robot_1', '--command', '/cmd_vel', '--address', '127.0.0.1', '--domain', DOMAIN)
    pair(start, robot, station, '--name', 'station', '--operator', invite=['--operator'])
    r = start(node('robot'), env_of(robot))
    r.wait('up')
    s = start(node('station'), env_of(station))
    r.wait('cmd 0.25')
    fleet(robot, 'revoke', 'station')
    time.sleep(2)
    count = r.text().count('cmd 0.25')
    time.sleep(2)
    assert r.text().count('cmd 0.25') == count, 'commands of a revoked station still arrive'
    r.stop()
    s.stop()
    # After a restart of the robot's nodes DDS refuses it as well.
    r = start(node('robot'), env_of(robot))
    r.wait('up')
    start(node('station'), env_of(station))
    time.sleep(8)
    assert 'chat' not in r.text().split()


def test_new_keys_without_stopping_the_others(start, two):
    station, robot = two
    r = start(node('robot'), env_of(robot))
    r.wait('up')
    before = (robot / 'current/keystore/enclaves/robot_1/key.pem').read_text()
    serve(start, station)
    s = start(node('station'), env_of(station))
    r.wait('cmd 0.25')
    r.stop()
    fleet(robot, 'renew')
    assert (robot / 'current/keystore/enclaves/robot_1/key.pem').read_text() != before
    r = start(node('robot'), env_of(robot))
    r.wait('cmd 0.25', 30)
    r.wait('chat hello', 30)
    assert s.process.poll() is None
    assert 'no change' in fleet(robot, 'update')


def test_check_finds_what_is_not_protected(start, two):
    station, robot = two
    env = env_of(robot)
    good = start(node('robot'), env)
    good.wait('up')
    clean = subprocess.run(['pqc_fleet', '--dir', robot, 'check'], env=env, capture_output=True, text=True, timeout=60)
    assert re.search(rf'ok +process {good.process.pid} ', clean.stdout), clean.stdout + clean.stderr
    assert not re.search(r'node /robot is visible', clean.stdout)
    bad = start(node('robot'), {**BASE, 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'})
    bad.wait('up')
    found = subprocess.run(['pqc_fleet', '--dir', robot, 'check'], env=env, capture_output=True, text=True, timeout=60)
    assert found.returncode == 1
    assert re.search(rf'NOT PROTECTED  process {bad.process.pid} ', found.stdout), found.stdout
    assert 'NOT PROTECTED  node /robot is visible' in found.stdout
    assert 'post-quantum' in found.stdout


def test_robot_cannot_become_operator(start, two):
    """Robots obey operators, so neither an ordinary invitation nor a renewal may create one."""
    from ros2_pqc_tool.authority import Authority
    from ros2_pqc_tool.common import Problem
    from ros2_pqc_tool.host import Host
    station, robot = two
    text, _ = pair(start, station, robot.parent / 'third', '--name', 'third', '--operator', ok=False)
    assert 'invite --operator' in text
    host = Host(robot)
    host.info['operator'] = True
    with pytest.raises(Problem, match='operator'):
        Authority(station / 'authority').renew(host.renewal())


def test_old_or_foreign_renewal_is_refused(two):
    from ros2_pqc_tool.authority import Authority
    from ros2_pqc_tool.common import Problem, seal
    from ros2_pqc_tool.host import Host
    station, robot = two
    old = Host(robot).renewal()
    Host(robot).apply(Authority(station / 'authority').renew(Host(robot).renewal()))
    with pytest.raises(Problem):
        Authority(station / 'authority').renew(old)
    foreign = Host(station)  # another member asks for keys in the name of the robot
    issued = Host(robot).bundle()['members']['robot_1']['issued']
    forged = seal('renewal', {'version': issued, 'request': Host(robot).request()}, *foreign._keys(foreign.info['keys']))
    with pytest.raises(Problem):
        Authority(station / 'authority').renew(forged)


def test_only_members_get_the_list_of_members(start, two):
    from ros2_pqc_tool import pairing
    from ros2_pqc_tool.authority import Authority
    from ros2_pqc_tool.common import Problem, seal
    from ros2_pqc_tool.host import Host
    station, robot = two
    serve(start, station)
    here, host = ('127.0.0.1', PORT), Host(robot)
    assert 'robot_1' in pairing.fetch(host, *here)  # control

    def refused(message):
        with pytest.raises(Problem) as error:
            pairing.ask(*here, message)
        assert 'robot_1' not in str(error.value) and '127.0.0.1' not in str(error.value)

    def nonce():
        return pairing.ask(*here, {'op': 'nonce'})['nonce']
    refused({'op': 'bundle'})
    refused({'op': 'bundle', 'request': '{}'})
    refused({'op': 'bundle', 'request': host.update_request('')})
    refused({'op': 'bundle', 'request': host.update_request('1.' + '0' * 64)})  # not a nonce of this server
    outsider = Host.create(robot.parent / 'outsider', 'robot_1', False, [], '', 'off', [])
    outsider.request()  # makes keys
    refused({'op': 'bundle', 'request': seal('update', {'name': 'robot_1', 'nonce': nonce()}, *outsider._keys(1))})
    refused({'op': 'renew', 'request': host.update_request(nonce())})

    # The answer to a renewal is lost: the old key still gets the bundle, and the new keys come into use.
    before = host.info['keys']
    pairing.ask(*here, {'op': 'renew', 'request': host.renewal()})
    fleet(robot, 'update')
    assert Host(robot).info['keys'] != before

    fleet(station, 'revoke', 'robot_1')
    refused({'op': 'bundle', 'request': Host(robot).update_request(nonce())})

    # The server was started before the revocation. A renewal of another member must not bring the robot back.
    fleet(station, 'renew')
    pairing.ask(*here, {'op': 'renew', 'request': Host(station).renewal()})
    assert Host(station).bundle()['members'].keys() == {'station'}

    secret = b'x' * 32
    pairing.check_nonce(secret, pairing.new_nonce(secret))
    made = pairing.new_nonce(secret)
    with pytest.MonkeyPatch.context() as patch:
        later = time.monotonic_ns() + 31_000_000_000
        patch.setattr(pairing.time, 'monotonic_ns', lambda: later)
        with pytest.raises(Problem, match='too old'):
            pairing.check_nonce(secret, made)
    assert Authority(station / 'authority').state['members'].keys() == {'station'}


def test_private_keys(two):
    station, robot = two
    for path in [*station.rglob('*.key'), *robot.rglob('*.key'), *robot.rglob('key.pem'), *station.rglob('key.pem')]:
        assert path.stat().st_mode & 0o077 == 0, path
    secrets = [p.read_bytes() for p in robot.rglob('*.key')]
    everything = b''.join(p.read_bytes() for p in station.rglob('*') if p.is_file())
    assert not any(s in everything for s in secrets)


# ---- where the parts meet ----

DRIVE = '''
import sys, threading, time, rclpy
from rclpy.node import Node
from rclpy.serialization import serialize_message
from geometry_msgs.msg import Twist
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint
role, args = sys.argv[1], sys.argv[2:]
rclpy.init()
n = Node(role)
say = lambda *a: print(*a, flush=True)
def spin(): rclpy.spin(n)
if role == "log":  # who sent it, its number, its age when it is executed, and its age according to the middleware
    def show(m, info):
        now = time.time()
        say(f"cmd {m.linear.x:g} {m.angular.z:g} {now - m.linear.y:.3f} {now - info['source_timestamp'] / 1e9:.3f}")
    s = n.create_subscription(Twist, args[0], lambda m: None, 100)
    say("up")
    while True:
        with s.handle:
            got = s.handle.take_message(Twist, False)
        if got: show(*got)
        else: time.sleep(0.002)
elif role == "nav":  # several publishers of one topic, as the servers of Nav2
    count = int(args[1])
    pubs = [n.create_publisher(Twist, args[0], 10) for _ in range(count)]
    threading.Thread(target=spin, daemon=True).start()
    time.sleep(float(args[2])); say("start")
    for i in range(int(args[3])):
        for k, p in enumerate(pubs):
            m = Twist(); m.linear.x, m.linear.y, m.angular.z = float(k + 1), time.time(), float(i); p.publish(m)
        time.sleep(0.05)
    say("sent"); time.sleep(60)
elif role == "arm":
    if args[0] == "sub":
        n.create_subscription(JointTrajectory, "/arm", lambda m: say("arm", len(m.points)), 10); say("up"); spin()
    p = n.create_publisher(JointTrajectory, "/arm", 10); time.sleep(3)
    m = JointTrajectory(joint_names=[f"joint_{i}" for i in range(6)])
    m.points = [JointTrajectoryPoint(positions=[1.0] * 6, velocities=[1.0] * 6, accelerations=[1.0] * 6) for _ in range(int(args[1]))]
    p.publish(m); time.sleep(60)
'''


def drive(*args):
    return [sys.executable, '-c', DRIVE, *map(str, args)]


def commands(p):
    return [tuple(map(float, line)) for line in re.findall(r'^cmd (\S+) (\S+) (\S+) (\S+)$', p.text(), re.M)]


def test_six_publishers_and_a_stop_button_all_reach_the_robot(start, two):
    """Nav2 has six publishers of /cmd_vel. Nodes of one host share its identity and must not cut each other off."""
    station, robot = two
    r = start(drive('log', '/cmd_vel'), env_of(robot))
    r.wait('up')
    nav = start(drive('nav', '/cmd_vel', 6, 5, 200), env_of(station))
    stop = start(drive('nav', '/cmd_vel', 1, 5, 200), {**env_of(station), 'PYTHONUNBUFFERED': '1'})
    nav.wait('sent', 60)
    stop.wait('sent', 60)
    time.sleep(1)
    got = [(x, i) for x, i, _, _ in commands(r)]
    for k in range(2, 7):
        assert [i for x, i in got if x == k] == list(range(200)), f'publisher {k}'
    assert sorted(i for x, i in got if x == 1) == sorted([*range(200)] * 2)  # the first one of nav, and stop
    assert 'not sent' not in nav.text() + stop.text()


def test_stopped_node_does_not_execute_old_commands(start, two):
    """Neither the process that receives for the host nor one that gets the commands from it."""
    station, robot = two
    first = start(drive('log', '/cmd_vel'), env_of(robot))
    first.wait('up')
    second = start(drive('log', '/cmd_vel'), env_of(robot))
    second.wait('up')
    start(drive('nav', '/cmd_vel', 1, 2, 400), env_of(station))
    for p in (first, second):
        p.wait('cmd 1 ')
    for p in (second, first):
        p.process.send_signal(signal.SIGSTOP)
        time.sleep(3)
        p.process.send_signal(signal.SIGCONT)
        time.sleep(2)
    for p in (first, second):
        ages = [(age, stamp) for _, _, age, stamp in commands(p)]
        assert len(ages) > 80 and max(a for a, _ in ages) < 0.6, max(ages)
        assert all(abs(a - s) < 0.1 for a, s in ages)  # a node that checks the age itself sees the truth
    assert 'dropped: older than 500 ms' in first.text() + second.text()
    # While the first one is stopped nothing can reach the second. It says why.
    assert f'process {first.process.pid}, which receives them for this host, does not respond' in second.text()


def test_two_robots_on_one_host_do_not_share_commands(start, tmp_path):
    """Different fleets, or two members in containers that share the network of the host."""
    a, b = tmp_path / 'a', tmp_path / 'b'
    for root in (a, b):
        fleet(root, 'secure', '--name', 'robot_1', '--command', '/cmd_vel', '--address', '127.0.0.1', '--domain', DOMAIN)
    first = start(drive('log', '/cmd_vel'), env_of(a))
    first.wait('up')
    second = start(drive('log', '/cmd_vel'), env_of(b))
    assert second.process.wait(20) != 0
    assert 'cannot listen on' in second.text()
    start(drive('nav', '/cmd_vel', 1, 1, 100), env_of(a))
    first.wait('cmd 1 ')


def test_deadline_events_are_refused_on_command_topics(two):
    """They would never fire, and a node may rely on them to stop the robot."""
    script = '''
import sys, rclpy
from geometry_msgs.msg import Twist
from std_msgs.msg import String
from rclpy.duration import Duration
from rclpy.node import Node
from rclpy.qos import QoSProfile
from rclpy.qos_event import SubscriptionEventCallbacks
rclpy.init()
kind, topic = (Twist, "/cmd_vel") if sys.argv[1] == "command" else (String, "/chat")
Node("x").create_subscription(kind, topic, print, QoSProfile(depth=1, deadline=Duration(seconds=1)),
                              event_callbacks=SubscriptionEventCallbacks(deadline=print))
print("created")'''
    for what, works in (('command', False), ('other', True)):
        done = subprocess.run([sys.executable, '-c', script, what], env=env_of(two[1]), capture_output=True, text=True, timeout=30)
        assert ('created' in done.stdout) == works, done.stderr


def test_first_large_trajectory_arrives(start, tmp_path):
    """A planner may send its trajectory only once."""
    robot = tmp_path / 'robot'
    fleet(robot, 'secure', '--name', 'robot_1', '--command', '/arm', '--address', '127.0.0.1', '--domain', DOMAIN)
    r = start(drive('arm', 'sub'), env_of(robot))
    r.wait('up')
    start(drive('arm', 'pub', 60), env_of(robot))
    r.wait('arm 60')


def signed(config, seconds=1.5):
    """How many commands the holder of these keys gets accepted by its receiver, according to send()."""
    from ros2_pqc_fast import TWIST, Sender
    sender = Sender('/cmd_vel', TWIST, str(config))
    try:
        return sender.wait_ready(seconds) and sender.send(bytes(48))
    finally:
        sender.close()


def receiver_of(root):
    from ros2_pqc_fast import TWIST, Receiver

    class Running:
        def __enter__(self):
            self.receiver, self.on = Receiver('/cmd_vel', TWIST, str(root / 'current/fast.yaml')), True
            self.thread = threading.Thread(target=self.run)
            self.thread.start()

        def run(self):
            while self.on:
                self.receiver.receive(0.05)

        def __exit__(self, *_):
            self.on = False
            self.thread.join()
            self.receiver.close()
    return Running()


def test_copied_key_is_out_after_one_renewal(start, two, tmp_path):
    station, robot = two
    thief = tmp_path / 'thief'
    shutil.copytree(station, thief, symlinks=True)
    serve(start, station)
    with receiver_of(robot):
        assert signed(thief / 'current/fast.yaml')  # control
        text = fleet(station, 'renew')
        assert '--revoke-old' in text and 'accept commands signed with the old key until' in text
        fleet(robot, 'update')
        time.sleep(1.5)
        assert signed(thief / 'current/fast.yaml') and signed(station / 'current/fast.yaml')  # nodes are not cut off
        import yaml
        ends = [e['not_after'] - time.time() for e in yaml.safe_load((robot / 'current/trust_store.yaml').read_text())['trusted_keys']
                if e['source_id'] == 'station' and 'not_after' in e]
        assert len(ends) == 1 and 3400 < ends[0] <= 3600
        shutil.copytree(station, tmp_path / 'thief2', symlinks=True)
        assert 'refuse the old keys' in fleet(station, 'renew', '--revoke-old')
        fleet(robot, 'update')
        time.sleep(1.5)
        assert not signed(thief / 'current/fast.yaml') and not signed(tmp_path / 'thief2/current/fast.yaml')
        assert signed(station / 'current/fast.yaml')


def test_robot_cannot_take_a_command_topic_by_itself(start, two):
    """Operators would send /e_stop to that robot only, and the others would not stop."""
    station, robot = two
    serve(start, station)
    (robot / 'host.json').write_text((robot / 'host.json').read_text().replace('"authority": "127.0.0.1:47799"', f'"authority": "127.0.0.1:{PORT}"'))
    text = fleet(robot, 'renew', '--command', '/e_stop', ok=False)
    assert 'pqc_fleet allow robot_1 /e_stop' in text
    assert '/e_stop' not in (station / 'current/fast.yaml').read_text()
    fleet(station, 'allow', 'robot_1', '/e_stop')
    fleet(robot, 'renew', '--command', '/e_stop')
    from ros2_pqc_tool.host import Host
    assert Host(robot).info['commands'] == ['/cmd_vel', '/e_stop']  # added, not replaced
    assert '/e_stop' in (station / 'current/fast.yaml').read_text()
    fleet(robot, 'renew', '--remove-command', '/e_stop')
    assert list(Host(robot).bundle()['members']['robot_1']['commands']) == ['/cmd_vel']
    fleet(robot, 'renew', '--command', '/e_stop', ok=False)  # allowed once
    fleet(station, 'renew', '--command', '/station/cmd_vel')  # this host holds the authority


def test_station_that_can_move_does_not_obey_robots(start, tmp_path):
    station, robot = tmp_path / 'station', tmp_path / 'robot'
    fleet(station, 'secure', '--name', 'station', '--operator', '--command', '/cmd_vel', '--address', '127.0.0.1', '--domain', DOMAIN)
    pair(start, station, robot, '--name', 'robot_1', '--command', '/robot_1/cmd_vel', '--address', '127.0.0.1')
    pair(start, station, tmp_path / 'second', '--name', 'second', '--operator', invite=['--operator'])
    import yaml
    bad = yaml.safe_load((robot / 'current/fast.yaml').read_text())
    own = yaml.safe_load((station / 'current/fast.yaml').read_text())['channels']['/cmd_vel']
    bad['channels'] = {'/cmd_vel': {'receiver_id': 'station', 'address': own['address']}}
    trust = yaml.safe_load((tmp_path / 'second/current/trust_store.yaml').read_text())
    for name in [*(tmp_path / 'second/current/').glob('*.pub')]:
        shutil.copy(name, robot / 'current' / name.name)
    (robot / 'current/bad_trust.yaml').write_text(yaml.safe_dump(trust))
    (robot / 'current/bad.yaml').write_text(yaml.safe_dump({**bad, 'trust_store': 'bad_trust.yaml'}))
    for name in ('bad_trust.yaml', 'bad.yaml'):
        (robot / 'current' / name).chmod(0o644)
    with receiver_of(station):
        assert signed(tmp_path / 'second/current/fast.yaml')  # another operator station may
        assert signed(station / 'current/fast.yaml')
        assert not signed(robot / 'current/bad.yaml')


def test_every_executed_command_leaves_evidence(start, two):
    station, robot = two
    assert 'no evidence yet' in fleet(robot, 'evidence')
    r = start(drive('log', '/cmd_vel'), env_of(robot))
    r.wait('up')
    nav = start(drive('nav', '/cmd_vel', 2, 3, 60), env_of(station))
    nav.wait('sent', 40)
    time.sleep(1)
    r.stop()
    executed = len(commands(r))
    assert executed == 120
    text = fleet(robot, 'evidence', '--print')
    assert f'/cmd_vel: {executed} commands signed by station' in text and 'all signatures are valid' in text
    assert len(re.findall(r'station  \d+  [12] ', text)) == executed
    fleet(station, 'renew')
    serve(start, station)
    fleet(robot, 'update')
    fleet(robot, 'evidence')  # with the key of that time
    log = robot / 'evidence/cmd_vel.jsonl'
    assert log.stat().st_mode & 0o077 == 0 and log.parent.stat().st_mode & 0o077 == 0
    lines = log.read_text().splitlines()
    record = json.loads(lines[1])['records'][0]['payload']
    log.write_text('\n'.join([lines[0], lines[1].replace(record, '00' * 48), *lines[2:]]) + '\n')
    text = fleet(robot, 'evidence', ok=False)
    assert 'was not signed' in text and 'changed or removed' in text


def test_evidence_of_one_topic_is_not_evidence_of_another(start, two):
    station, robot = two
    r = start(drive('log', '/cmd_vel'), env_of(robot))
    r.wait('up')
    start(drive('nav', '/cmd_vel', 1, 1, 60), env_of(station)).wait('sent', 40)
    time.sleep(1)
    r.stop()
    log = robot / 'evidence/cmd_vel.jsonl'
    assert 'all signatures are valid' in fleet(robot, 'evidence')
    renamed = shutil.copy(log, robot / 'evidence/arm.jsonl')
    assert 'another topic' in fleet(robot, 'evidence', ok=False)
    os.unlink(renamed)
    lines = log.read_text().splitlines()
    again = json.dumps({**json.loads(lines[-1]), 'previous': hashlib.sha256(lines[-1].encode()).hexdigest()})
    log.write_text('\n'.join([*lines, again]) + '\n')
    text = fleet(robot, 'evidence', ok=False)
    assert 'listed twice' in text and '1 problem(s)' in text


def test_hostile_requests_do_not_stop_the_server(start, two):
    from ros2_pqc_tool import pairing
    from ros2_pqc_tool.common import Problem, pack
    from ros2_pqc_tool.host import Host
    station, robot = two
    server = serve(start, station)

    def send(data):
        with socket.create_connection(('127.0.0.1', PORT), 5) as s:
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
            s.settimeout(5)
            return s.recv(1000)
    deep = json.dumps({'kind': 'update', 'algorithm': 'ML-DSA-44+Ed25519', 'body': '{}', 'public_keys': [pack(b'abc')] * 2,
                       'signatures': [pack(b'abc')] * 2})
    for data in (b'', b'[]', b'[' * 200000, b'{"op":' + b'[' * 200000, b'\xff\xfe', json.dumps({'op': 'bundle', 'request': deep}).encode(),
                 json.dumps({'op': 'bundle', 'request': '[' * 200000}).encode(), json.dumps({'op': 'renew', 'request': '1'}).encode()):
        assert b'error' in send(data), data[:40]
    idle = [socket.create_connection(('127.0.0.1', PORT), 5) for _ in range(3)]  # they never send anything
    begin = time.monotonic()
    pairing.fetch(Host(robot), '127.0.0.1', PORT)
    assert time.monotonic() - begin < 3
    for s in idle:
        s.close()
    assert server.process.poll() is None
    with pytest.raises(Problem, match='no invitation'):
        pairing.ask('127.0.0.1', PORT, {'op': 'join', 'request': 'x', 'mac': 'x'})


def test_answers_of_the_server_cannot_control_the_terminal(monkeypatch):
    from ros2_pqc_tool import pairing
    from ros2_pqc_tool.common import Problem
    with socket.create_server(('127.0.0.1', 0)) as server:
        def answer():
            connection, _ = server.accept()
            with connection:
                while connection.recv(1000):
                    pass
                connection.sendall(json.dumps({'error': 'no\x1b[2Jsuch\nmember'}).encode())
        thread = threading.Thread(target=answer)
        thread.start()
        with pytest.raises(Problem, match=r'answered: no\?\[2Jsuch\?member$'):
            pairing.ask('127.0.0.1', server.getsockname()[1], {})
        thread.join()


def test_malformed_command_does_not_end_the_node(start, two):
    """From a station that has valid keys but a broken program."""
    from ros2_pqc_fast import Sender
    station, robot = two
    fleet(station, 'renew', '--command', '/arm')
    r = start(drive('arm', 'sub'), env_of(station))
    r.wait('up')
    sender = Sender('/arm', 'trajectory_msgs/msg/JointTrajectory', str(station / 'current/fast.yaml'))
    assert sender.wait_ready(5)
    for payload in (b'\0\1\0\0' + b'\xff' * 40, b'\0\1\0\0', b'', b'\7'):
        sender.send(payload)
        time.sleep(0.2)
    sender.close()
    start(drive('arm', 'pub', 5), env_of(station))
    r.wait('arm 5')
    assert 'dropped' in r.text()


def test_wrong_codes_do_not_end_an_invitation(start, tmp_path):
    from ros2_pqc_tool import pairing
    from ros2_pqc_tool.common import Problem
    station = tmp_path / 'station'
    fleet(station, 'secure', '--name', 'station', '--operator')
    invitation = start(['pqc_fleet', '--dir', station, 'invite', '--port', PORT, '--listen', '127.0.0.1'], {**BASE, 'PYTHONUNBUFFERED': '1'})
    code = invitation.wait(r'([A-Z2-7]{4}-){3}[A-Z2-7]{4}').group(0)
    time.sleep(0.3)
    for _ in range(15):
        with pytest.raises(Problem, match='wrong code'):
            pairing.ask('127.0.0.1', PORT, {'op': 'join', 'request': 'x', 'mac': 'x'})
    fleet(tmp_path / 'robot', 'join', '127.0.0.1', code, '--port', PORT, '--name', 'robot_1', '--command', '/cmd_vel')
    assert invitation.process.wait(10) == 0
    assert 'operators send it the commands on /cmd_vel' in invitation.text()


def test_repeated_answer_does_not_hide_a_revocation(start, two):
    """Somebody on the way answers "update" with a recording from before a member was removed."""
    from ros2_pqc_tool import pairing
    from ros2_pqc_tool.common import Problem
    from ros2_pqc_tool.host import Host
    station, robot = two
    serve(start, station)
    host, real, recorded = Host(robot), pairing.ask, {}

    def ask(address, port, message, replay=False):
        if message['op'] == 'bundle' and replay:
            return recorded
        answer = real(address, port, message)
        if message['op'] == 'bundle':
            recorded.update(answer)
        return answer
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pairing, 'ask', ask)
        host.apply(pairing.fetch(host, '127.0.0.1', PORT))  # control: the present answer is taken
        patch.setattr(pairing, 'ask', lambda *a: ask(*a, replay=True))
        with pytest.raises(Problem, match='does not prove'):
            pairing.fetch(host, '127.0.0.1', PORT)


def test_restored_authority_is_noticed(two, tmp_path):
    from ros2_pqc_tool.authority import Authority
    from ros2_pqc_tool.common import Problem
    from ros2_pqc_tool.host import Host
    station, robot = two
    backup = tmp_path / 'backup'
    shutil.copytree(station / 'authority', backup)
    third = Host.create(tmp_path / 'third', 'third', False, [], '', 'off', [])
    Host(robot).apply(Authority(station / 'authority').admit(third.request(), False))
    other = Host.create(tmp_path / 'other', 'other', False, [], '', 'off', [])
    with pytest.raises(Problem, match='backup'):  # the same version, but another list
        Host(robot).apply(Authority(backup).admit(other.request(), False))


def test_members_are_limited(two):
    from ros2_pqc_tool.common import Problem, check_member
    check_member('a', '10.0.0.1', [f'/t{i}' for i in range(16)])
    for address, topics in (('999.1.2.3', []), ('10.0.0.1', [f'/t{i}' for i in range(17)]), ('', ['/' + 'a' * 300]), (None, [])):
        with pytest.raises(Problem):
            check_member('a', address, topics)


def test_check_notices_the_wrong_middleware(start, two):
    """A shell from before the first command topic was added still names the plain middleware."""
    station, robot = two
    env = env_of(robot)
    old = start(node('robot'), {**env, 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'})
    old.wait('up')
    found = subprocess.run(['pqc_fleet', '--dir', robot, 'check'], env=env, capture_output=True, text=True, timeout=60)
    assert found.returncode == 1
    assert re.search(rf'NOT PROTECTED  process {old.process.pid} .*rmw_fastrtps_cpp', found.stdout, re.S), found.stdout


def test_check_does_not_vouch_for_what_it_cannot_see(two, monkeypatch):
    from ros2_pqc_tool import check
    from ros2_pqc_tool.host import Host
    host = Host(two[1])
    for name, value in host.environment().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(check, 'listen_in_plain_text', lambda environment: [])
    own = (1, 'node', dict(host.environment()), {'rmw_pqc_cpp', 'rmw_fastrtps_cpp'})
    other = (2, 'node', {**host.environment(), 'ROS_SECURITY_KEYSTORE': '/elsewhere'}, {'rmw_fastrtps_cpp'})
    libraries = '/opt/ros/humble/lib/lib{}.so\n'.format
    unknown, helpers = (check.middlewares(''.join(map(libraries, names))) for names in (
        ('rmw_implementation', 'rmw_zenoh_cpp'), ('rmw_implementation', 'rmw_fastrtps_shared_cpp', 'rmw_dds_common__rosidl_typesupport_cpp')))
    assert unknown == {'rmw_zenoh_cpp'} and helpers == set()
    for processes, result, text in (([own], 0, 'no unprotected'), ([own, (3, '/opt/driver', None, set())], 2, 'NOT EVERYTHING'),
                                    ([own, other], 2, 'NOT EVERYTHING'), ([(4, 'node', dict(host.environment()), unknown)], 1, '1 problem'),
                                    ([own, (5, 'plain DDS', dict(host.environment()), set())], 2, 'NOT EVERYTHING')):
        monkeypatch.setattr(check, 'ros_processes', lambda processes=processes: processes)
        said = []
        assert check.run(host, said.append) == result, said
        assert text in said[-1]
    monkeypatch.setattr(check, 'ros_processes', lambda: [own])
    for free, warned in ((2_000_000_000, False), (100_000_000, True)):
        monkeypatch.setattr(check.shutil, 'disk_usage', lambda path, free=free: argparse.Namespace(free=free))
        said = []
        check.run(host, said.append)
        assert any('LOW DISK SPACE' in line for line in said) == warned


def test_check_with_sudo_looks_at_the_same_directory(two, monkeypatch):
    from ros2_pqc_tool import cli
    ran = []
    monkeypatch.setenv('ROS2_PQC_DIR', str(two[1]))
    monkeypatch.setattr(cli.os, 'geteuid', lambda: 1000)
    monkeypatch.setattr(cli.os, 'execvp', lambda file, args: ran.append(args) or sys.exit(0))
    monkeypatch.setattr(sys, 'argv', ['pqc_fleet', 'check', '--root'])
    with pytest.raises(SystemExit):
        cli.main()
    assert f'ROS2_PQC_DIR={two[1]}' in ran[0]


def test_invite_answers_the_others_before_it_ends(monkeypatch):
    from ros2_pqc_tool import pairing
    done = []

    class Fleet:
        state = {'members': {'x': {'commands': {}}}}

        def admit(self, request, operator):
            return 'bundle'

        def renew(self, request):
            time.sleep(0.7)
            done.append(request)
            return 'bundle'
    monkeypatch.setattr(pairing, 'unseal', lambda kind, blob: ({'name': 'x', 'request': blob}, None))
    code = pairing.new_code()

    def ask(delay, message):
        time.sleep(delay)
        pairing.ask('127.0.0.1', PORT, message)
    asking = [threading.Thread(target=ask, args=item) for item in (
        (0.3, {'op': 'renew', 'request': 'a'}), (0.5, {'op': 'join', 'request': 'r', 'mac': pairing.mac(code, 'request', 'r')}),
        (0.7, {'op': 'renew', 'request': 'b'}))]
    for thread in asking:
        thread.start()
    assert pairing.serve(Fleet(), '127.0.0.1', PORT, code, 20) == 'x'
    assert sorted(done) == ['a', 'b']
    for thread in asking:
        thread.join(5)


def test_opting_out_on_a_protected_host_keeps_plain_topics_local(two, tmp_path):
    robot, link = two[1], tmp_path / 'link'
    link.symlink_to(robot)
    script = ('. "$(ros2 pkg prefix ros2_pqc_tool)/share/ros2_pqc_tool/environment/secure_default.sh"; '
              'echo "[${FASTRTPS_DEFAULT_PROFILES_FILE-}][${RMW_IMPLEMENTATION-}]"')
    for directory, value, expected in ((robot, 'false', '[][]'), (link, 'false', '[][]'),
                                       (robot, 'true', f'[{robot}/current/dds.xml][rmw_pqc_cpp]')):
        env = {**env_of(robot), 'ROS2_PQC_DIR': str(directory), 'ROS_SECURITY_ENABLE': value}
        done = subprocess.run(['sh', '-c', script], env=env, capture_output=True, text=True, timeout=30)
        assert done.stdout.strip() == expected, done.stderr
