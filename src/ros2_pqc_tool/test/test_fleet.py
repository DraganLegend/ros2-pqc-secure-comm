"""Unmodified ROS 2 nodes under the protection of pqc_fleet. "Hosts" are separate directories on one machine;
review/one-command/hosts.sh repeats the network parts with separate network namespaces."""
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

BASE = {k: v for k, v in os.environ.items() if not k.startswith(('ROS_SECURITY', 'ROS2_PQC', 'RMW_', 'FASTRTPS', 'FASTDDS'))}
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


HOOK = '. "$(ros2 pkg prefix ros2_pqc_tool)/share/ros2_pqc_tool/environment/secure_default.sh"; '


def shell(command, **env):
    """What a new shell gets, and what it is told."""
    done = subprocess.run(['bash', '-c', HOOK + command], env={**BASE, **env}, capture_output=True, text=True, timeout=30, check=True)
    return done.stdout.split(), done.stderr


@pytest.mark.skipif(any(map(os.path.exists, ('/etc/ros2_pqc', '/var/lib/ros2_pqc/protected'))), reason='this host is set up')
def test_host_that_was_never_set_up_is_left_alone():
    """The package alone changes nothing, but says so."""
    out, told = shell('env | grep -E "^(ROS_|RMW_|FAST)" | sort')
    assert out == sorted(f'{k}={v}' for k, v in BASE.items() if re.match('ROS_|RMW_|FAST', k))
    assert 'NOT protected' in told
    assert shell('true', ROS_SECURITY_ENABLE='false')[1] == ''  # somebody decided it


def test_protected_host_stays_protected(two):
    robot = two[1]
    enabled = 'echo "$ROS_SECURITY_ENABLE $ROS_SECURITY_STRATEGY $ROS_SECURITY_KEYSTORE"'
    wanted = ['true', 'Enforce', str(robot / 'current/keystore')]
    assert shell(enabled, ROS2_PQC_DIR=str(robot)) == (wanted, '')
    assert shell(enabled, ROS2_PQC_DIR=str(robot), ROS_SECURITY_ENABLE='') == (wanted, '')  # empty is no decision
    assert 'PLAIN TEXT' in shell('true', ROS2_PQC_DIR=str(robot), ROS_SECURITY_ENABLE='false')[1]
    (robot / 'current').rename(robot / 'lost')
    out, told = shell(enabled, ROS2_PQC_DIR=str(robot))
    assert out == wanted and 'must be protected' in told


def test_leave(two):
    station, robot = two
    assert 'nothing was changed' in fleet(robot, 'leave', ok=False)
    assert (robot / 'current/env').exists()
    text = fleet(robot, 'leave', '--yes')
    assert 'PLAIN TEXT' in text and 'pqc_fleet revoke robot_1' in text
    assert not robot.exists()
    kept, = robot.parent.glob('robot.left-*')
    kept.rename(robot)
    assert 'authority' in fleet(station, 'leave', ok=False)
    assert fleet(robot, 'network', 'off')  # usable again


def test_not_set_up_means_no_node(start, tmp_path):
    """Where protection is demanded, here by ROS2_PQC_DIR."""
    for name in ('rmw_fastrtps_cpp', 'rmw_pqc_cpp'):
        env = {**BASE, 'ROS2_PQC_DIR': str(tmp_path / 'none'), 'RMW_IMPLEMENTATION': name}
        p = start(['bash', '-c', HOOK + 'exec "$@"', '-', *node('robot')], env)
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
    option = [] if os.environ.get('ROS_DISTRO') == 'humble' else ['--topics']
    record = start(['ros2', 'bag', 'record', '-o', bag, *option, '/cmd_vel', '/chat'], env_of(robot))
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


def test_mixed_distributions_are_reported(start, tmp_path, monkeypatch):
    """DDS Security of Humble and later distributions refuse each other, which would otherwise look like a dead network."""
    for ours, theirs, warned in (('humble', 'jazzy', True), ('jazzy', 'lyrical', False)):
        monkeypatch.setitem(BASE, 'ROS_DISTRO', ours)
        fleet(tmp_path / ours, 'secure', '--name', 'station', '--operator')
        monkeypatch.setitem(BASE, 'ROS_DISTRO', theirs)
        text, _ = pair(start, tmp_path / ours, tmp_path / f'{theirs}-robot', '--name', 'robot_1')
        assert ('only signed command topics' in text) == warned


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
