"""Attacks on the channel, run against the real endpoints over loopback UDP and shared memory.

`Relay` sits between sender and receiver like an attacker on the network: it sees, drops, delays, changes
and repeats datagrams.
"""
import contextlib
import hashlib
import json
import math
import os
import random as random_module
import re
import resource
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
from geometry_msgs.msg import Twist

from ros2_pqc_fast import TWIST, Receiver, Sender, decode_twist, encode_twist
from ros2_pqc_fast.evidence import check_line, check_log, topic_of

INIT, RESPONSE, AUTH, CONTROL, DATA, AUDIT, KEYS, ALIVE = 1, 2, 3, 4, 5, 6, 9, 10
AFTER_COOKIE = 28  # offset in INIT
HEADER = 32
SETUP = [sys.executable, '-m', 'ros2_pqc_fast.setup_cli']


def configure(directory, *args, ok=True):
    result = subprocess.run([*SETUP, '--dir', str(directory), *map(str, args)], capture_output=True, text=True)
    assert (result.returncode == 0) == ok, result.stderr
    return result.stdout


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def edit(path, change):
    import yaml
    content = yaml.safe_load(path.read_text())
    change(content)
    path.write_text(yaml.safe_dump(content))


class World:
    """One robot and one commander with exchanged keys."""

    def __init__(self, root, relay=False, robot=None, commander=None):
        self.root, self.port = root, free_port()
        self.robot, self.commander = root / 'robot', root / 'commander'
        self.relay = Relay(self.port) if relay else None
        configure(self.robot, 'init', '--source-id', 'robot_1', '--scope', '/robot_1')
        configure(self.robot, 'channel', '/cmd_vel', '--listen', f'127.0.0.1:{self.port}')
        configure(self.commander, 'init', '--source-id', 'commander_1', '--scope', '/robot_1')
        configure(self.commander, 'channel', '/cmd_vel', '--to', 'robot_1', '--address',
              f'127.0.0.1:{self.relay.port if relay else self.port}')
        configure(self.robot, 'trust', '--source-id', 'commander_1', '--public-key', self.commander / 'identity-1.pub')
        configure(self.commander, 'trust', '--source-id', 'robot_1', '--public-key', self.robot / 'identity-1.pub')
        if relay:
            robot = {'shared_memory': False, **(robot or {})}
        for who, extra in ((self.robot, robot), (self.commander, commander)):
            edit(who / 'fast.yaml', lambda c, extra=extra: c['channels']['/cmd_vel'].update(extra or {}))
        self.open = []

    def sender(self, directory=None, topic='/cmd_vel', type_name=TWIST):
        self.open.append(Sender(topic, type_name, str((directory or self.commander) / 'fast.yaml')))
        return self.open[-1]

    def receiver(self, directory=None):
        reader = Reader(Receiver('/cmd_vel', TWIST, str((directory or self.robot) / 'fast.yaml')))
        self.open.append(reader)
        return reader

    def close(self):
        for item in reversed(self.open):
            item.close()
        if self.relay:
            self.relay.close()


class Reader:
    """Receives continuously, as a node would."""

    def __init__(self, receiver):
        self.receiver, self.got, self.running = receiver, [], True
        self.thread = threading.Thread(target=self._run)
        self.thread.start()

    def _run(self):
        while self.running:
            item = self.receiver.receive(0.05)
            if item:
                self.got.append(item)

    def wait(self, count, timeout=3.0):
        limit = time.monotonic() + timeout
        while len(self.got) < count and time.monotonic() < limit:
            time.sleep(0.005)
        return [item[0] for item in self.got]

    def stat(self, name, minimum=1, timeout=3.0):
        limit = time.monotonic() + timeout
        while self.receiver.stats()[name] < minimum and time.monotonic() < limit:
            time.sleep(0.005)
        return self.receiver.stats()[name]

    def close(self):
        if self.running:
            self.running = False
            self.thread.join()
            self.receiver.close()


class Relay:
    def __init__(self, target):
        self.front = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.front.bind(('127.0.0.1', 0))
        self.back = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.back.connect(('127.0.0.1', target))
        self.port = self.front.getsockname()[1]
        self.client, self.seen, self.running = None, [], True
        self.filter = lambda frame: frame  # return None to drop
        self.threads = [threading.Thread(target=self._run, args=(up,)) for up in (True, False)]
        for thread in self.threads:
            thread.start()

    def _run(self, up):
        source = self.front if up else self.back
        source.settimeout(0.05)
        while self.running:
            try:
                frame, address = source.recvfrom(65536)
            except (TimeoutError, socket.timeout, ConnectionRefusedError):
                continue
            if up:
                self.client = address
            self.seen.append(frame)
            frame = self.filter(frame)
            if frame is not None:
                self.to_receiver(frame) if up else self.front.sendto(frame, self.client)

    def to_receiver(self, frame):
        try:
            self.back.send(frame)
        except ConnectionRefusedError:
            pass

    def frames(self, kind):
        return [frame for frame in self.seen if frame[0] == kind]

    def close(self):
        self.running = False
        for thread in self.threads:
            thread.join()
        self.front.close()
        self.back.close()


@pytest.fixture
def world(tmp_path):
    made = []

    def make(name='w', **options):
        (tmp_path / name).mkdir()
        made.append(World(tmp_path / name, **options))
        return made[-1]
    yield make
    for item in made:
        item.close()


def flip(frame, position, mask=1):
    return frame[:position] + bytes([frame[position] ^ mask]) + frame[position + 1:]


def command(value=1.0):
    message = Twist()
    message.linear.x = value
    return encode_twist(message)


def connected(w):
    robot, commander = w.receiver(), w.sender()
    assert commander.wait_ready(5)
    return robot, commander


@pytest.mark.parametrize('shared_memory', [True, False])
def test_delivers_in_order(world, shared_memory):
    robot, commander = connected(world(robot={'shared_memory': shared_memory}))
    assert commander.uses_shared_memory() == shared_memory
    sent = [command(float(i)) for i in range(300)]
    for payload in sent:
        assert commander.send(payload)
        time.sleep(0.001)
    assert robot.wait(300) == sent
    assert [item[3] for item in robot.got] == list(range(1, 301))
    assert robot.got[0][1] == 'commander_1' and all(0 <= item[4] < 200e6 for item in robot.got)
    assert robot.stat('audited', 300) == 300


@pytest.mark.parametrize('shared_memory, size, too_large', [
    (True, 0, 2097), (True, 1, 2097), (True, 1024, 2097), (True, 2096, 2097), (False, 60000, 60001)])
def test_payload_sizes(world, shared_memory, size, too_large):
    robot, commander = connected(world(robot={'shared_memory': shared_memory}))
    payload = os.urandom(size)
    assert commander.send(payload)
    assert robot.wait(1) == [payload]
    with pytest.raises(RuntimeError):
        commander.send(bytes(60001))
    if shared_memory:  # larger ones go by datagram; the first of them is lost and send() says so
        assert commander.uses_shared_memory()
        assert not commander.send(bytes(too_large))
        assert commander.wait_ready(5) and commander.send(bytes(too_large))
        assert robot.wait(2) == [payload, bytes(too_large)]
        assert not commander.uses_shared_memory()


def test_twist_values():
    message = Twist()
    message.linear.y, message.angular.z = -1.5, 0.25
    assert decode_twist(encode_twist(message)) == message
    for bad in (math.nan, math.inf, -math.inf):
        message.angular.x = bad
        with pytest.raises(ValueError):
            encode_twist(message)
        with pytest.raises(ValueError):
            decode_twist(struct.pack('<6d', bad, 0, 0, 0, 0, 0))


# ---- not configured means refused ----

def test_refuses_to_open_when_not_configured(world, monkeypatch, tmp_path):
    w = world()
    monkeypatch.setenv('ROS2_PQC_CONFIG', str(tmp_path / 'missing.yaml'))
    for kind in (Sender, Receiver):
        with pytest.raises(RuntimeError, match='not configured'):
            kind('/cmd_vel', TWIST)
    with pytest.raises(RuntimeError, match='no channel'):
        w.sender(topic='/other')


@pytest.mark.parametrize('damage', [
    lambda d: os.chmod(d / 'identity-1.key', 0o640),
    lambda d: (d / 'identity-1.key').write_bytes(b'short'),
    lambda d: (d / 'trust_store.yaml').write_text('trusted_keys: ['),
    lambda d: (d / 'fast.yaml').write_text((d / 'fast.yaml').read_text() + 'encryption: false\n'),
    lambda d: (d / 'fast.yaml').write_text((d / 'fast.yaml').read_text() + 'scope: /robot_2\n'),
    lambda d: (d / 'fast.yaml').write_text((d / 'fast.yaml').read_text() + '  /cmd_vel: {listen: "0.0.0.0:1"}\n'),
    lambda d: os.chmod(d / 'fast.yaml', 0o666),
    lambda d: os.chmod(d / 'trust_store.yaml', 0o620),
])
def test_refuses_damaged_configuration(world, damage):
    w = world()
    damage(w.commander)
    with pytest.raises(RuntimeError):
        w.sender()


def test_send_without_session_sends_nothing(world):
    w = world(relay=True)
    commander = w.sender()  # no receiver is running
    time.sleep(0.3)
    assert not commander.send(command())
    assert not commander.wait_ready(0.1)
    assert {frame[0] for frame in w.relay.seen} == {INIT}


# ---- an attacker on the network ----

def test_payload_is_not_visible(world):
    w = world(relay=True)
    robot, commander = connected(w)
    secret = os.urandom(48)
    commander.send(secret)
    assert robot.wait(1) == [secret]
    robot.stat('audited')
    assert w.relay.frames(DATA) and not any(secret[:8] in frame for frame in w.relay.seen)


def test_changed_records_are_refused(world):
    w = world(relay=True, commander={'ttl_ms': 60000}, robot={'ttl_ms': 60000})
    robot, commander = connected(w)
    w.relay.filter = lambda f: None if f[0] == DATA else f
    commander.send(command())
    time.sleep(0.2)
    original, = w.relay.frames(DATA)
    for position in range(len(original)):
        w.relay.to_receiver(flip(original, position))
    for cut in (0, 1, HEADER, len(original) - 1):
        w.relay.to_receiver(original[:cut])
    w.relay.to_receiver(original + b'\0')
    time.sleep(0.3)
    assert robot.got == []
    w.relay.to_receiver(original)  # its counter must not have been used up
    assert robot.wait(1) == [command()]


def test_replay_and_old_commands_are_refused(world):
    w = world(relay=True)
    robot, commander = connected(w)
    for i in range(5):
        commander.send(command(float(i)))
    robot.wait(5)
    for frame in w.relay.frames(DATA):
        w.relay.to_receiver(frame)
    assert robot.stat('replayed', 5) == 5
    assert len(robot.got) == 5


def test_delayed_commands_expire(world):
    w = world(relay=True, commander={'ttl_ms': 100})
    robot, commander = connected(w)
    w.relay.filter = lambda f: None if f[0] == DATA else f
    commander.send(command())
    time.sleep(0.15)
    w.relay.to_receiver(w.relay.frames(DATA)[0])
    assert robot.stat('expired') == 1
    assert robot.got == []


def test_receiver_limits_the_ttl_of_the_sender(world):
    w = world(relay=True, commander={'ttl_ms': 60000}, robot={'ttl_ms': 100})
    robot, commander = connected(w)
    w.relay.filter = lambda f: None if f[0] == DATA else f
    commander.send(command())
    time.sleep(0.15)
    w.relay.to_receiver(w.relay.frames(DATA)[0])
    assert robot.stat('expired') == 1 and robot.got == []


def test_restarted_receiver_refuses_old_commands_and_recovers(world):
    w = world(relay=True, commander={'ttl_ms': 60000}, robot={'ttl_ms': 60000})
    robot, commander = connected(w)
    commander.send(command())
    robot.wait(1)
    robot.close()
    robot = w.receiver()
    for frame in w.relay.seen[:]:
        if frame[0] in (INIT, AUTH, DATA):
            w.relay.to_receiver(frame)
    assert robot.stat('unknown_session') >= 1
    limit = time.monotonic() + 5
    while not robot.got and time.monotonic() < limit:
        commander.send(command(2.0))
        time.sleep(0.01)
    assert robot.got and robot.got[0][0] == command(2.0)
    assert robot.stat('audited') >= 1


def test_changed_handshake_never_gives_a_session(world):
    """Covers downgrade and key substitution: every byte of the three messages is authenticated."""
    w = world(relay=True)
    robot = w.receiver()
    for kind, positions in ((INIT, (0, 1, 2, 4, 12, 28, 60, 92, 124, 1307, 1316)),
                            (RESPONSE, (0, 1, 2, 4, 12, 20, 52, 84, 1171, 1172, 1200, 2000, -1)),
                            (AUTH, (0, 1, 2, 4, 12, 20, 28, 32, 40, 41, 1000, -1))):
        for position in positions:
            w.relay.filter = lambda f, k=kind, p=position: flip(f, p % len(f)) if f[0] == k else f
            commander = w.sender()
            assert not commander.wait_ready(0.25), (kind, position)
            commander.close()
            time.sleep(0.25)  # stay below the handshake rate limit
    w.relay.filter = lambda f: f
    time.sleep(1.5)
    assert w.sender().wait_ready(5)
    assert robot.receiver.stats()['handshakes'] == 1


def test_replayed_handshake_does_not_disturb_a_session(world):
    w = world(relay=True)
    robot, commander = connected(w)
    for _ in range(3):
        for frame in w.relay.frames(INIT) + w.relay.frames(AUTH):
            w.relay.to_receiver(frame)
    commander.send(command())
    assert robot.wait(1) == [command()]
    assert robot.receiver.stats()['handshakes'] == 1


def test_handshake_flood_does_not_stop_commands(world):
    w = world(relay=True)
    robot, commander = connected(w)
    init = w.relay.frames(INIT)[-1]  # with a valid cookie
    stop = threading.Event()

    def flood():
        while not stop.is_set():
            w.relay.to_receiver(init[:AFTER_COOKIE] + os.urandom(32) + init[AFTER_COOKIE + 32:])
            time.sleep(0.0005)
    thread = threading.Thread(target=flood)
    thread.start()
    try:
        for i in range(100):
            assert commander.send(command(float(i)))
            time.sleep(0.01)
        assert len(robot.wait(100)) == 100
        assert robot.receiver.stats()['handshakes_refused'] > 100
    finally:
        stop.set()
        thread.join()


def test_forged_control_messages_are_ignored(world):
    w = world(relay=True)
    robot, commander = connected(w)
    time.sleep(0.3)
    control = w.relay.frames(CONTROL)
    w.relay.filter = lambda f: None if f[0] == CONTROL else f
    for frame in control + [flip(frame, 40) for frame in control]:
        w.relay.front.sendto(frame, w.relay.client)  # repeats must not count as a sign of life
    time.sleep(0.6)
    assert not commander.send(command())


def test_flood_without_cookie_does_not_stop_a_new_session(world):
    w = world(relay=True)
    w.receiver()
    first = w.sender()
    assert first.wait_ready(5)
    first.close()
    init = w.relay.frames(INIT)[0]
    stop = threading.Event()

    def flood():
        while not stop.is_set():
            w.relay.to_receiver(init[:12] + os.urandom(48) + init[60:])
            time.sleep(0.0002)
    thread = threading.Thread(target=flood)
    thread.start()
    try:
        time.sleep(0.5)
        assert w.sender().wait_ready(2)
    finally:
        stop.set()
        thread.join()


def test_receive_returns_on_time_while_flooded(world):
    w = world()
    channel = Receiver('/cmd_vel', TWIST, str(w.robot / 'fast.yaml'))
    code = ("import socket,sys\ns=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)\ns.connect(('127.0.0.1',int(sys.argv[1])))\n"
            "while True:\n  try: s.send(b'x')\n  except OSError: pass\n")
    floods = [subprocess.Popen([sys.executable, '-c', code, str(w.port)]) for _ in range(3)]
    try:
        time.sleep(0.5)
        for _ in range(50):
            start = time.monotonic()
            assert channel.receive(0.02) is None
            assert time.monotonic() - start < 0.2
    finally:
        for process in floods:
            process.kill()
            process.wait()
        channel.close()


def test_copied_auth_does_not_redirect_replies(world):
    w = world(relay=True)
    w.receiver()
    other = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def race(frame):
        if frame[0] == AUTH:
            other.sendto(frame, ('127.0.0.1', w.port))
            time.sleep(0.005)
        return frame
    w.relay.filter = race
    assert w.sender().wait_ready(3)
    other.close()


def test_delayed_response_does_not_give_a_useless_session(world):
    w = world(relay=True, commander={'ttl_ms': 200})
    robot = w.receiver()

    def delay(frame):
        if frame[0] == RESPONSE:
            time.sleep(0.25)
        return frame
    w.relay.filter = delay
    commander = w.sender()
    assert not commander.wait_ready(1.5)
    w.relay.filter = lambda f: f
    assert commander.wait_ready(5) and commander.send(command())
    assert robot.wait(1) == [command()]


def test_unused_sessions_do_not_pile_up(world):
    w = world(relay=True)
    robot = w.receiver()
    w.relay.filter = lambda f: None if f[0] == CONTROL else f
    w.sender()
    robot.stat('handshakes', 5, 10)
    w.relay.seen.clear()
    time.sleep(1)
    assert len({frame[4:12] for frame in w.relay.frames(CONTROL)}) <= 5  # about one new session every 0.6 s


# ---- identities ----

def test_untrusted_and_impersonated_senders_are_refused(world):
    w, other = world(), world('other')
    robot = w.receiver()
    # Unknown identity, then the trusted source_id with another key, then also the trusted key_id.
    for step in ('unknown', 'source_id', 'key_id'):
        def change(content, step=step):
            content['channels']['/cmd_vel']['address'] = f'127.0.0.1:{w.port}'
            if step == 'unknown':
                content['identity']['source_id'] = 'stranger'
            else:
                content['identity']['source_id'] = 'commander_1'
            if step == 'key_id':
                content['identity']['key_id'] = re.search('key_id: (.*)', (w.commander / 'fast.yaml').read_text())[1]
        edit(other.commander / 'fast.yaml', change)
        # The attacker accepts the real robot.
        if step == 'unknown':
            configure(other.commander, 'trust', '--source-id', 'robot_1', '--public-key', w.robot / 'identity-1.pub')
        commander = w.sender(other.commander)
        assert not commander.wait_ready(1), step
        commander.close()
    assert robot.receiver.stats()['handshakes'] == 0
    assert robot.receiver.stats()['handshakes_refused'] >= 3


def test_impersonated_receiver_is_refused(world):
    w, other = world(), world('other')
    edit(other.robot / 'fast.yaml', lambda c: (
        c['channels']['/cmd_vel'].update(listen=f'127.0.0.1:{w.port}'),
        c['identity'].update(key_id=re.search('key_id: (.*)', (w.robot / 'fast.yaml').read_text())[1])))
    configure(other.robot, 'trust', '--source-id', 'commander_1', '--public-key', w.commander / 'identity-1.pub')
    w.receiver(other.robot)
    commander = w.sender()
    assert not commander.wait_ready(1)
    assert not commander.send(command())


def test_robots_do_not_accept_each_others_sessions(world):
    w = world()
    edit(w.robot / 'fast.yaml', lambda c: c['identity'].update(source_id='robot_2'))
    robot, commander = w.receiver(), w.sender()
    assert not commander.wait_ready(1)
    assert robot.receiver.stats()['handshakes'] == 0


@pytest.mark.parametrize('what', ['scope', 'type'])
def test_different_context_is_refused(world, what):
    w = world()
    robot = w.receiver()
    if what == 'scope':
        edit(w.commander / 'fast.yaml', lambda c: c.update(scope='/robot_2'))
    commander = w.sender(type_name=TWIST if what == 'scope' else 'std_msgs/msg/String')
    assert not commander.wait_ready(1)
    assert robot.receiver.stats()['handshakes'] == 0


@pytest.mark.parametrize('how', ['revoke', 'damage', 'delete'])
def test_revocation_closes_a_running_session(world, how):
    w = world()
    robot, commander = connected(w)
    commander.send(command())
    assert len(robot.wait(1)) == 1
    store = w.robot / 'trust_store.yaml'
    if how == 'revoke':
        configure(w.robot, 'revoke', '--source-id', 'commander_1')
    elif how == 'damage':
        store.write_text('nonsense')
    else:
        store.rename(store.with_suffix('.old'))
    time.sleep(1.3)
    count = len(robot.got)
    for _ in range(50):
        commander.send(command())
        time.sleep(0.01)
    assert len(robot.got) == count
    assert not commander.wait_ready(0.1)


def test_removing_a_key_file_revokes_it(world):
    w = world()
    robot, commander = connected(w)
    for path in w.robot.glob('mldsa44-*.pub'):
        path.rename(path.with_suffix('.gone'))
    time.sleep(1.8)
    assert not commander.send(command()) and robot.got == []


def test_receiver_revoked_during_the_handshake(world):
    w = world(relay=True)
    w.receiver()
    held = threading.Event()

    def hold(frame):
        if frame[0] == CONTROL and not held.is_set():
            configure(w.commander, 'revoke', '--source-id', 'robot_1')
            held.set()
        return frame
    w.relay.filter = hold
    commander = w.sender()
    assert held.wait(5)
    time.sleep(1.8)
    assert not commander.send(command())


def test_log_does_not_repeat_control_characters(world, capfd):
    w = world()
    edit(w.commander / 'fast.yaml', lambda c: c['identity'].update(source_id='x\n[ros2_pqc_fast] session\x1b[31m'))
    w.receiver()
    assert not w.sender().wait_ready(0.5)
    errors = capfd.readouterr().err
    assert 'key not trusted: (x?[ros2_pqc_fast] session?[31m' in errors


# ---- application mistakes ----

def test_forked_child_cannot_use_the_channel(world):
    w = world(relay=True)
    robot, commander = connected(w)
    child = os.fork()
    if child == 0:
        try:
            commander.send(command(1.0))
        except RuntimeError:
            os._exit(7)
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 7
    assert commander.send(command(2.0))
    assert robot.wait(1) == [command(2.0)]


def test_close_while_receiving(world):
    w = world()
    channel = Receiver('/cmd_vel', TWIST, str(w.robot / 'fast.yaml'))
    results = []
    thread = threading.Thread(target=lambda: results.append(channel.receive(0.5)))
    thread.start()
    time.sleep(0.1)
    with pytest.raises(RuntimeError, match='already running'):
        channel.receive(0.1)
    channel.close()
    thread.join()
    assert results == [None]
    with pytest.raises(RuntimeError, match='closed'):
        channel.receive(0.1)


def test_setup_does_not_replace_a_trust_store(world):
    w = world()
    (w.robot / 'fast.yaml').rename(w.robot / 'fast.old')
    configure(w.robot, 'init', '--source-id', 'robot_1', '--scope', '/robot_1', ok=False)
    configure(w.robot, 'trust', '--source-id', 'x', '--public-key', w.robot / 'identity-1.pub', '--fingerprint', '00',
              ok=False)


def test_setup_leaves_the_files_of_pqc_fleet_alone(world):
    """It would report success although nothing changes, or the next pqc_fleet command would undo it."""
    w = world()
    (w.robot / 'host.json').write_text('{}')
    configure(w.robot, 'revoke', '--source-id', 'commander_1', ok=False)
    (w.robot / 'versions/1').mkdir(parents=True)
    configure(w.robot / 'versions/1', 'revoke', '--source-id', 'commander_1', ok=False)


def test_key_rotation(world):
    w = world()
    robot, commander = connected(w)
    commander.close()
    configure(w.commander, 'rotate')
    refused = w.sender()
    assert not refused.wait_ready(0.7)
    refused.close()
    configure(w.robot, 'trust', '--source-id', 'commander_1', '--public-key', w.commander / 'identity-2.pub')
    time.sleep(1.2)
    commander = w.sender()
    assert commander.wait_ready(5) and commander.send(command())
    assert robot.wait(1) == [command()]


# ---- sessions over time ----

def test_key_with_an_end_is_refused_afterwards(world):
    w = world()
    edit(w.robot / 'trust_store.yaml', lambda c: c['trusted_keys'][0].update(not_after=int(time.time()) + 4))
    robot, commander = connected(w)
    assert commander.send(command()) and robot.wait(1) == [command()]
    time.sleep(5.5)  # nobody touches the file
    count = len(robot.got)
    for _ in range(50):
        commander.send(command(2.0))
        time.sleep(0.01)
    assert len(robot.got) == count
    assert not w.sender().wait_ready(1.5)


def test_peer_that_only_receives_commands_cannot_send_any(world):
    """A station trusts the robots it commands. That must not let them command a station which can move itself."""
    w = world()
    robot, commander = connected(w)  # control: with the default they may
    commander.close()
    edit(w.robot / 'trust_store.yaml', lambda c: c['trusted_keys'][0].update(commands=False))
    time.sleep(1.5)
    assert not w.sender().wait_ready(1.5)
    edit(w.commander / 'trust_store.yaml', lambda c: c['trusted_keys'][0].update(commands=False))
    edit(w.robot / 'trust_store.yaml', lambda c: c['trusted_keys'][0].update(commands=True))
    time.sleep(1.5)
    assert w.sender().wait_ready(5)  # the other direction does not need it


@pytest.mark.parametrize('shared_memory', [True, False])
def test_rekeying_loses_nothing(world, shared_memory):
    robot, commander = connected(world(robot={'shared_memory': shared_memory}, commander={'rekey_s': 1}))
    sent = [command(float(i)) for i in range(350)]
    for payload in sent:
        assert commander.send(payload)
        time.sleep(0.01)
    assert robot.wait(350) == sent
    assert robot.receiver.stats()['handshakes'] >= 3
    assert robot.stat('audited', 350) == 350


def test_old_session_is_refused_after_rekeying(world):
    w = world(relay=True, commander={'rekey_s': 1, 'ttl_ms': 60000}, robot={'ttl_ms': 60000})
    robot, commander = connected(w)
    w.relay.filter = lambda f: None if f[0] == DATA else f
    commander.send(command(1.0))  # withheld by the attacker
    time.sleep(1.5)
    w.relay.filter = lambda f: f
    commander.send(command(2.0))
    assert robot.wait(1) == [command(2.0)]
    w.relay.to_receiver(w.relay.frames(DATA)[0])
    robot.stat('unknown_session')
    assert robot.wait(2, 0.3) == [command(2.0)]


# ---- several nodes of one host command the same robot ----

def publish(sender, value, rate, seconds, sent):
    """Like a node with a timer. Appends the payloads that send() reported as sent."""
    start = time.monotonic()
    for i in range(int(rate * seconds)):
        time.sleep(max(0.0, start + i / rate - time.monotonic()))
        payload = struct.pack('<2d4d', value, i, 0, 0, 0, 0)
        if sender.send(payload):
            sent.append(payload)


@pytest.mark.parametrize('shared_memory', [True, False])
@pytest.mark.parametrize('nodes', [2, 3, 6])
def test_publishers_with_the_same_identity_do_not_replace_each_other(world, nodes, shared_memory):
    """The nodes of a host share its identity. Nav2 alone has six publishers of /cmd_vel."""
    w = world(robot={'shared_memory': shared_memory}, commander={'rekey_s': 2})
    robot = w.receiver()
    senders = [w.sender() for _ in range(nodes)]
    assert all(sender.wait_ready(5) for sender in senders)
    sent = [[] for _ in senders]
    threads = [threading.Thread(target=publish, args=(sender, float(k), 20, 6, sent[k])) for k, sender in enumerate(senders)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    got = robot.wait(120 * nodes)
    for k in range(nodes):
        assert len(sent[k]) == 120
        assert [p for p in got if struct.unpack_from('<d', p)[0] == k] == sent[k]  # all of them, in order, once


def test_rare_stop_commands_arrive_next_to_a_busy_node(world):
    w = world(commander={'rekey_s': 2})
    robot, driver, stopper = w.receiver(), w.sender(), w.sender()
    assert driver.wait_ready(5) and stopper.wait_ready(5)
    sent = []
    thread = threading.Thread(target=publish, args=(driver, 1.0, 50, 12, sent))
    thread.start()
    for i in range(10):
        time.sleep(1.1)
        stop = struct.pack('<2d4d', 0, i, 0, 0, 0, 0)
        assert stopper.send(stop)
        limit = time.monotonic() + 0.3
        while stop not in [item[0] for item in robot.got] and time.monotonic() < limit:
            time.sleep(0.005)
        assert stop in [item[0] for item in robot.got]
    thread.join()
    assert len(sent) == 600


def test_a_busy_node_does_not_hold_up_the_others(world):
    """The reader takes turns: commands of a slow node arrive while another node always has one waiting."""
    w = world()
    receiver = Receiver('/cmd_vel', TWIST, str(w.robot / 'fast.yaml'))
    w.open.append(receiver)
    robot = Reader(receiver)
    busy, rare = w.sender(), w.sender()
    assert busy.wait_ready(5) and rare.wait_ready(5)
    robot.running = False
    robot.thread.join()
    for i in range(40):
        assert busy.send(command(1.0))
    assert rare.send(command(0.0))
    first = [receiver.receive(0.2)[0] for _ in range(3)]
    assert command(0.0) in first


def test_sessions_of_ended_publishers_are_removed(world):
    w = world(relay=True)
    robot = w.receiver()
    for _ in range(40):  # more than the limit for publishers at the same time
        sender = Sender('/cmd_vel', TWIST, str(w.commander / 'fast.yaml'))
        assert sender.wait_ready(5) and sender.send(command())
        assert w.relay.frames(CONTROL)
        sender.close()
    assert len(robot.wait(40)) == 40
    time.sleep(2)
    w.relay.seen.clear()
    time.sleep(0.5)
    assert w.relay.frames(CONTROL) == []


def test_session_of_a_silent_publisher_is_removed(world):
    """A node that was killed cannot say goodbye."""
    w = world(relay=True)
    robot, commander = connected(w)
    w.relay.filter = lambda f: None if f[0] == ALIVE else f
    time.sleep(3)
    assert commander.send(command()) and robot.wait(1) == [command()]
    time.sleep(3.5)
    assert robot.stat('handshakes', 2, 5) >= 2  # the old session was dropped, and the living node noticed at once
    assert commander.wait_ready(2) and commander.send(command(2.0))
    assert robot.wait(2)[-1] == command(2.0)


def test_number_of_publishers_is_limited(world):
    w = world()
    robot = w.receiver()
    senders = [w.sender() for _ in range(32)]
    assert all(sender.wait_ready(15) for sender in senders)
    extra = w.sender()
    assert not extra.wait_ready(1.5) and not extra.send(command())
    for i, sender in enumerate(senders):  # those that have a session keep it
        assert sender.send(command(float(i)))
    assert sorted(robot.wait(32)) == sorted(command(float(i)) for i in range(32))
    senders[0].close()
    assert extra.wait_ready(5) and extra.send(command(99.0))
    assert robot.wait(33)[-1] == command(99.0)


def test_sender_knows_at_once_that_its_session_was_closed(world):
    w = world()
    robot, commander = connected(w)
    configure(w.robot, 'revoke', '--source-id', 'commander_1')
    limit = time.monotonic() + 3
    while commander.send(command()) and time.monotonic() < limit:
        time.sleep(0.002)
    refused = time.monotonic()
    count = len(robot.got)
    time.sleep(0.2)
    assert refused < limit and len(robot.got) == count
    assert robot.receiver.stats()['unknown_session'] <= 5


# ---- signed evidence ----

def test_audit_log_proves_who_commanded_what(world):
    w = world(robot={'audit_log': 'audit.jsonl'}, commander={'audit_period_ms': 50})
    robot, commander = connected(w)
    sent = [command(float(i)) for i in range(20)]
    for payload in sent:
        commander.send(payload)
        time.sleep(0.01)
    assert robot.stat('audited', 20) == 20
    lines = (w.robot / 'audit.jsonl').read_text().splitlines()
    key = (w.commander / 'identity-1.pub').read_bytes()
    assert [payload for _, payload in check_log('\n'.join(lines), key)] == sent
    with pytest.raises(ValueError, match='not signed'):
        check_line(lines[0].replace(sent[0].hex(), command(9.0).hex()), key)
    with pytest.raises(ValueError, match='batch signature'):
        check_line(lines[0], (w.robot / 'identity-1.pub').read_bytes())


def test_audit_log_is_chained_and_includes_the_last_commands(world):
    w = world(robot={'audit_log': 'audit.jsonl'}, commander={'audit_period_ms': 50})
    for restart in range(2):
        robot, commander = connected(w)
        commander.send(command(1.0))
        robot.stat('audited')
        commander.send(command(2.0))
        robot.wait(2)
        commander.close()
        robot.close()
    lines = (w.robot / 'audit.jsonl').read_text().splitlines()
    entries = [json.loads(line) for line in lines]
    assert entries[0]['previous'] == '00' * 32
    for before, entry in zip(lines, entries[1:]):
        assert entry['previous'] == hashlib.sha256(before.encode()).hexdigest()
    logged = [record['payload'] for entry in entries for record in entry['records']]
    assert logged == [command(1.0).hex(), command(2.0).hex()] * 2


def test_unwritable_audit_log_closes_the_session(world):
    w = world(robot={'audit_log': '/dev/full'}, commander={'audit_period_ms': 50})
    robot, commander = connected(w)
    commander.send(command())
    time.sleep(1.5)
    assert not commander.send(command())
    assert len(robot.got) == 1


def test_commands_are_accepted_again_once_evidence_can_be_written(world):
    w = world(robot={'audit_log': 'audit.jsonl'}, commander={'audit_period_ms': 50})
    log, key = w.robot / 'audit.jsonl', (w.commander / 'identity-1.pub').read_bytes()
    robot, commander = connected(w)
    commander.send(command(0.0))
    robot.stat('audited')
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (log.stat().st_size + 100, hard))  # the next line fits only in part
    try:
        assert commander.send(command(1.0))
        time.sleep(1.5)
        assert not commander.send(command(2.0)) and not commander.wait_ready(1)
        assert log.read_text().endswith('}\n')  # nothing of that line is left
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
    assert commander.wait_ready(5) and commander.send(command(3.0))  # without a restart
    assert robot.stat('audited', 2, 5) >= 2
    robot.close()
    accepted = [payload for *_, payload in check_log(log.read_text(), key)]
    assert accepted == [command(0.0), command(1.0), command(3.0)] == [payload for payload, *_ in robot.got]


@pytest.mark.skipif(shutil.disk_usage('/dev/shm').total > 100_000_000, reason='needs a small /dev/shm, as in a container')
def test_oldest_evidence_makes_room_on_a_full_disk(world):
    folder = Path(tempfile.mkdtemp(dir='/dev/shm'))
    fill, log = folder / 'fill', folder / 'audit.jsonl'
    w = world(robot={'audit_log': str(log), 'audit_max_mb': 1, 'shared_memory': False}, commander={'audit_period_ms': 50})
    try:
        robot, commander = connected(w)

        def drive(n):
            for _ in range(n):
                assert commander.send(command())
                time.sleep(0.001)
        drive(1200)
        robot.stat('audited', 1200)
        before = sorted(folder.glob('audit.jsonl.*'))
        assert len(before) > 2
        with fill.open('wb', buffering=0) as handle, contextlib.suppress(OSError):
            while handle.write(bytes(4096)):
                pass
        drive(600)
        assert robot.stat('audited', 1800) == 1800 and robot.stat('accepted') == 1800
        assert not before[0].exists() and shutil.disk_usage(folder).free < 1_000_000
    finally:
        for file in list(folder.iterdir()):
            file.unlink()
        folder.rmdir()


@pytest.mark.skipif(os.geteuid() != 0, reason='needs root')
@pytest.mark.parametrize('trap', ['fifo', 'link', 'numbered fifo', 'numbered link'])
def test_owner_of_the_evidence_directory_cannot_trap_root(world, tmp_path, trap):
    w = world(robot={'audit_log': 'audit.jsonl'})
    path = w.robot / ('audit.jsonl.5' if 'numbered' in trap else 'audit.jsonl')
    secret = tmp_path / 'secret'
    secret.write_text('PIN 4711')
    os.mkfifo(path) if 'fifo' in trap else path.symlink_to(secret)
    begin = time.monotonic()
    with pytest.raises(RuntimeError, match='cannot (open|read)'):
        w.receiver()
    assert time.monotonic() - begin < 5 and secret.read_text() == 'PIN 4711'


def test_evidence_counts_once_and_for_its_own_topic(world):
    w = world(robot={'audit_log': 'audit.jsonl'}, commander={'audit_period_ms': 50})
    robot, commander = connected(w)
    for i in range(3):
        commander.send(command(float(i)))
        time.sleep(0.01)
    robot.stat('audited', 3)
    line = (w.robot / 'audit.jsonl').read_text().splitlines()[0]
    key = (w.commander / 'identity-1.pub').read_bytes()
    assert topic_of(json.loads(line)) == '/cmd_vel'
    with pytest.raises(ValueError, match='another topic'):
        topic_of({**json.loads(line), 'topic_hex': b'/arm'.hex()})
    with pytest.raises(ValueError, match='another topic'):
        list(check_log(line.replace(b'/cmd_vel'.hex(), b'/e_stop'.hex()), key))
    again = json.dumps({**json.loads(line), 'previous': hashlib.sha256(line.encode()).hexdigest()})
    assert check_line(again, key)
    with pytest.raises(ValueError, match='twice'):
        list(check_log(f'{line}\n{again}\n', key))
    entry = json.loads(line)
    entry['records'] = entry['records'][:1] * 2
    with pytest.raises(ValueError, match='twice'):
        list(check_log(json.dumps(entry), key))


@pytest.mark.parametrize('shared_memory', [True, False])
def test_every_command_is_provable_without_batch_signatures(world, shared_memory):
    """A sender that withholds its batch signatures has still signed each command before it was carried out."""
    w = world(robot={'audit_log': 'audit.jsonl', 'shared_memory': shared_memory}, commander={'audit_period_ms': 2000})
    robot, commander = connected(w)
    sent = [command(float(i)) for i in range(100)]  # more than one batch of keys
    for payload in sent:
        assert commander.send(payload)
        time.sleep(0.005)
    assert robot.wait(100) == sent
    robot.close()  # the batch signature for the last commands never comes
    lines = (w.robot / 'audit.jsonl').read_text().splitlines()
    key = (w.commander / 'identity-1.pub').read_bytes()
    assert [payload for _, payload in check_log('\n'.join(lines), key)] == sent
    last = lines[-1]
    assert 'one_time_keys' in last
    with pytest.raises(ValueError, match='not signed'):
        check_line(last.replace(sent[-1].hex(), command(9.0).hex()), key)
    signature = json.loads(last)['records'][-1]['one_time_signature']
    with pytest.raises(ValueError, match='not signed'):
        check_line(last.replace(signature, flip(bytes.fromhex(signature), 700).hex()), key)
    with pytest.raises(ValueError, match='changed or removed'):
        list(check_log('\n'.join(lines[1:]), key))


def test_lost_batch_signatures_do_not_interrupt_the_session(world):
    w = world(relay=True, commander={'audit_period_ms': 50}, robot={'audit_log': 'audit.jsonl'})
    robot, commander = connected(w)
    w.relay.filter = lambda f: None if f[0] == AUDIT else f
    limit, sent = time.monotonic() + 8, 0
    while not robot.receiver.stats()['one_time_only'] and time.monotonic() < limit:
        assert commander.send(command())
        sent += 1
        time.sleep(0.05)
    assert robot.receiver.stats()['one_time_only'] > 0
    robot.close()
    log = (w.robot / 'audit.jsonl').read_text()
    assert len(list(check_log(log, (w.commander / 'identity-1.pub').read_bytes()))) == sent


def test_no_commands_before_the_one_time_keys_arrive(world):
    w = world(relay=True)
    robot = w.receiver()
    w.relay.filter = lambda f: None if f[0] == KEYS else f
    commander = w.sender()
    assert not commander.wait_ready(1.5)
    assert not commander.send(command())
    w.relay.filter = lambda f: f
    assert commander.wait_ready(5) and commander.send(command())
    assert robot.wait(1) == [command()]


@pytest.mark.parametrize('loss', [0.1, 0.3])
def test_packet_loss_loses_commands_but_nothing_else(world, loss):
    """Handshakes, one-time keys and batch signatures are repeated until they arrive; every accepted command is proven."""
    random = random_module.Random(1)
    w = world(relay=True, commander={'rekey_s': 2, 'audit_period_ms': 50}, robot={'audit_log': 'audit.jsonl'})
    w.relay.filter = lambda f: None if random.random() < loss else f
    robot, commander = w.receiver(), w.sender()
    assert commander.wait_ready(10)
    sent = 0
    for i in range(700):
        sent += commander.send(command(float(i)))
        time.sleep(0.01)
    w.relay.filter = lambda f: f
    time.sleep(0.5)
    stats = robot.receiver.stats()
    got = [item[0] for item in robot.got]
    assert len(got) > (1 - loss) * sent * 0.8 and sent > 500
    assert stats['unsigned'] == stats['forged'] == 0 and stats['handshakes'] >= 3
    robot.close()
    log = (w.robot / 'audit.jsonl').read_text()
    proven = [payload for _, payload in check_log(log, (w.commander / 'identity-1.pub').read_bytes())]
    assert sorted(proven) == sorted(got)


def test_long_burst_is_refused_not_sent_unsigned(world):
    w = world()
    robot, commander = connected(w)
    results = [commander.send(command(float(i))) for i in range(5000)]
    assert not all(results)
    time.sleep(1)
    assert commander.send(command())
    accepted = robot.receiver.stats()
    assert accepted['unsigned'] == 0 and accepted['forged'] == 0


def test_command_executed_just_before_the_session_closes_is_provable(world):
    w = world(robot={'audit_log': 'audit.jsonl'})
    commander = w.sender()
    receiver = Receiver('/cmd_vel', TWIST, str(w.robot / 'fast.yaml'))
    item, limit = None, time.monotonic() + 5
    while not item and time.monotonic() < limit:
        commander.send(command(3.0))
        item = receiver.receive(0.05)
    assert item
    # The application is busy with the command while the key is revoked and the session goes away.
    configure(w.robot, 'revoke', '--source-id', 'commander_1')
    time.sleep(2)
    receiver.close()
    log = (w.robot / 'audit.jsonl').read_text()
    assert [payload for _, payload in check_log(log, (w.commander / 'identity-1.pub').read_bytes())] == [item[0]]


def test_send_reports_success_only_for_commands_it_sends(world):
    """Also when commands are handed to the polling helper thread while the one-time keys run out."""
    w = world(commander={'wait': 'spin'})
    robot, commander = connected(w)
    reported = 0
    for i in range(30000):
        reported += commander.send(command(float(i)))
        pause = time.perf_counter() + 20e-6
        while time.perf_counter() < pause:
            pass
    assert reported < 30000  # the keys did run out
    time.sleep(1)
    before = len(robot.got)
    assert commander.send(command())
    robot.wait(before + 1)
    assert robot.got[-1][3] == reported + 1  # the counter


def test_audit_log_stays_below_its_limit(world):
    w = world(robot={'audit_log': 'audit.jsonl', 'audit_max_mb': 1, 'shared_memory': False}, commander={'audit_period_ms': 100})
    log, key = w.robot / 'audit.jsonl', (w.commander / 'identity-1.pub').read_bytes()

    def parts():
        full = sorted((p for p in w.robot.glob('audit.jsonl.*')), key=lambda p: int(p.suffix[1:]))
        return [*full, log]
    sent = []
    for restart in range(2):  # the chain goes on after a restart
        robot, commander = connected(w)
        for i in range(2500):
            sent.append(command(float(restart * 10000 + i)))
            assert commander.send(sent[-1])
            time.sleep(0.001)
        assert robot.stat('audited', 2500) == 2500
        commander.close()
        robot.close()
    files = parts()
    assert len(files) == 8 and int(files[0].suffix[1:]) > 1  # the oldest parts were removed
    assert sum(p.stat().st_size for p in files) <= 1_000_000
    assert all(p.stat().st_mode & 0o077 == 0 for p in files)
    lines = [line for p in files for line in p.read_text().splitlines()]
    for before, line in zip(lines, lines[1:]):
        assert json.loads(line)['previous'] == hashlib.sha256(before.encode()).hexdigest()
    kept = [payload for line in lines for _, payload in check_line(line, key)]
    assert kept == sent[-len(kept):] and len(kept) > 1000

    # Half a line, as after a power cut: the next line is not appended to it.
    with log.open('a') as handle:
        handle.write('{"previous":"')
    robot, commander = connected(w)
    assert commander.send(command(5.0))
    robot.stat('audited')
    robot.close()
    *_, broken, last = log.read_text().splitlines()
    assert broken == '{"previous":"' and json.loads(last)['previous'] == hashlib.sha256(broken.encode()).hexdigest()
    assert [payload for _, payload in check_line(last, key)] == [command(5.0)]


def test_evidence_cannot_be_read_in_two_ways(world):
    w = world(robot={'audit_log': 'audit.jsonl'}, commander={'audit_period_ms': 50})
    robot, commander = connected(w)
    commander.send(command(1.0))
    robot.stat('audited')
    line = (w.robot / 'audit.jsonl').read_text().splitlines()[0]
    key = (w.commander / 'identity-1.pub').read_bytes()
    record = json.loads(line)['records'][0]
    assert check_line(line, key)
    # The hash covers header and payload together, so their boundary must not be up to whoever keeps the log.
    moved = line.replace(record['header'], record['header'] + record['payload'][:16]).replace(
        f'"payload":"{record["payload"]}"', f'"payload":"{record["payload"][16:]}"')
    assert moved != line
    with pytest.raises(ValueError, match='header'):
        check_line(moved, key)
    twice = line.replace('"payload":', f'"payload":"{command(9.0).hex()}","payload":')
    with pytest.raises(ValueError, match='repeated'):
        check_line(twice, key)


# ---- gateway for unmodified nodes ----

def test_gateway_does_not_start_without_keys(tmp_path):
    prefix = subprocess.check_output(['ros2', 'pkg', 'prefix', 'ros2_pqc_fast'], text=True).strip()
    for role in ('commander', 'robot'):
        result = subprocess.run([f'{prefix}/lib/ros2_pqc_fast/pqc_gateway', '--ros-args', '-p', f'role:={role}', '-p',
                                 'plain_topic:=/plain', '-p', f'config:={tmp_path}/none.yaml'],
                                capture_output=True, text=True, timeout=20)
        assert result.returncode == 1 and 'not configured' in result.stderr


def test_gateways_do_not_form_a_loop(world):
    import rclpy
    w = world()
    prefix = subprocess.check_output(['ros2', 'pkg', 'prefix', 'ros2_pqc_fast'], text=True).strip()
    env = dict(os.environ, ROS_DOMAIN_ID=str(os.getpid() % 90 + 10), ROS_LOCALHOST_ONLY='1')
    gateways = [subprocess.Popen(
        [f'{prefix}/lib/ros2_pqc_fast/pqc_gateway', '--ros-args', '-p', f'role:={role}', '-p', f'plain_topic:={plain}',
         '-p', f'config:={directory}/fast.yaml'], env=env)
        for role, directory, plain in (('robot', w.robot, '/cmd_vel'), ('commander', w.commander, '/cmd_vel'),)]
    context = rclpy.Context()
    os.environ.update(ROS_LOCALHOST_ONLY='1')
    rclpy.init(context=context, domain_id=int(env['ROS_DOMAIN_ID']))
    node = rclpy.create_node('looptest', context=context)
    executor = rclpy.executors.SingleThreadedExecutor(context=context)
    executor.add_node(node)
    got = []
    node.create_subscription(Twist, '/cmd_vel', got.append, 10)
    publisher = node.create_publisher(Twist, '/cmd_vel', 10)
    try:
        time.sleep(4)
        publisher.publish(Twist())
        limit = time.monotonic() + 2
        while time.monotonic() < limit:
            executor.spin_once(timeout_sec=0.1)
        assert len(got) == 1  # only our own message
    finally:
        for gateway in gateways:
            gateway.terminate()
            gateway.wait(10)
        node.destroy_node()
        rclpy.shutdown(context=context)


def _target(link):
    try:
        return os.readlink(link)
    except FileNotFoundError:  # the descriptor used for listing the directory
        return ''


def test_no_shared_memory_is_left_behind(world):
    def rings():
        return [link for link in Path('/proc/self/fd').iterdir() if link.is_symlink() and 'pqcf-ring' in _target(link)]
    w = world()
    connected(w)
    assert rings() == []  # mapped, but nobody else can open it any more


def test_one_commander_drives_two_robots_of_a_group(tmp_path):
    """One topic and one session per robot; the scope names the group, the identity names the robot."""
    ports = {robot: free_port() for robot in ('robot_1', 'robot_2')}
    commander = tmp_path / 'commander'
    configure(commander, 'init', '--source-id', 'commander_1', '--scope', '/fleet_a')
    for robot, port in ports.items():
        configure(tmp_path / robot, 'init', '--source-id', robot, '--scope', '/fleet_a')
        configure(tmp_path / robot, 'channel', f'/{robot}/cmd_vel', '--listen', f'127.0.0.1:{port}')
        configure(tmp_path / robot, 'trust', '--source-id', 'commander_1', '--public-key', commander / 'identity-1.pub')
        configure(commander, 'channel', f'/{robot}/cmd_vel', '--to', robot, '--address', f'127.0.0.1:{port}')
        configure(commander, 'trust', '--source-id', robot, '--public-key', tmp_path / robot / 'identity-1.pub')
    readers = {r: Reader(Receiver(f'/{r}/cmd_vel', TWIST, str(tmp_path / r / 'fast.yaml'))) for r in ports}
    senders = {r: Sender(f'/{r}/cmd_vel', TWIST, str(commander / 'fast.yaml')) for r in ports}
    misdirected = None
    try:
        for robot, sender in senders.items():
            assert sender.wait_ready(5)
            for i in range(20):
                assert sender.send(f'{robot} {i}'.encode())
        for robot, reader in readers.items():
            assert reader.wait(20) == [f'{robot} {i}'.encode() for i in range(20)]
        # Commands for robot_2 that are led to robot_1, a trusted member of the same group, are refused.
        senders['robot_2'].close()
        edit(commander / 'fast.yaml',
             lambda c: c['channels']['/robot_2/cmd_vel'].update(address=f'127.0.0.1:{ports["robot_1"]}'))
        misdirected = Sender('/robot_2/cmd_vel', TWIST, str(commander / 'fast.yaml'))
        assert not misdirected.wait_ready(1.5)
        assert not misdirected.send(b'x')
        assert len(readers['robot_1'].got) == 20
    finally:
        for item in [*senders.values(), *readers.values(), *([misdirected] if misdirected else [])]:
            item.close()


def test_same_host_always_uses_shared_memory(world):
    """The segment id is random; ids starting with white space once made 1 session in 40 fall back to UDP."""
    w = world()
    receiver = w.receiver()
    assert receiver
    for _ in range(200):
        sender = Sender('/cmd_vel', TWIST, str(w.commander / 'fast.yaml'))
        try:
            assert sender.wait_ready(5)
            assert sender.uses_shared_memory()
        finally:
            sender.close()


@pytest.mark.parametrize('rate', [10, 100])
def test_ctrl_c_stops_a_python_receiver_while_commands_arrive(world, rate):
    pair = world()
    loop = ('import sys\n'
            'from ros2_pqc_fast import TWIST, Receiver, decode_twist\n'
            'receiver = Receiver("/cmd_vel", TWIST, sys.argv[1])\n'
            'print("ready", flush=True)\n'
            'count = 0\n'
            'try:\n'
            '    while True:\n'
            '        if receiver.receive(0.1, decode_twist):\n'
            '            count += 1\n'
            'except KeyboardInterrupt:\n'
            '    print("stopped after", count, flush=True)\n')
    for _ in range(4):  # a single attempt could stop by luck
        robot = subprocess.Popen([sys.executable, '-c', loop, str(pair.robot / 'fast.yaml')], stdout=subprocess.PIPE,
                                 text=True)
        try:
            assert robot.stdout.readline() == 'ready\n'
            sender = pair.sender()
            assert sender.wait_ready(5)
            end = time.monotonic() + 1.5  # by then the receiver polls ahead of each command
            interrupted = False
            while robot.poll() is None and time.monotonic() < end + 2:
                sender.send(encode_twist(Twist()))
                time.sleep(1 / rate)
                if not interrupted and time.monotonic() > end:
                    robot.send_signal(signal.SIGINT)
                    interrupted = True
            assert robot.poll() == 0, 'still running 2 s after Ctrl-C'
            assert int(robot.stdout.read().split()[-1]) > 5
            sender.close()
        finally:
            robot.kill()
            robot.wait()


def test_timeouts_out_of_range_neither_return_at_once_nor_overflow(world):
    pair = world()
    receiver, sender = Receiver('/cmd_vel', TWIST, str(pair.robot / 'fast.yaml')), pair.sender()
    got = []
    thread = threading.Thread(target=lambda: got.append(receiver.receive(float('inf'))), daemon=True)
    thread.start()
    assert sender.wait_ready(float('inf'))
    time.sleep(0.3)
    assert thread.is_alive()
    assert sender.send(encode_twist(Twist()))
    thread.join(3)
    assert got and got[0]
    for wait in (receiver.receive, sender.wait_ready):
        with pytest.raises(ValueError):
            wait(float('nan'))
    assert receiver.receive(-1) is None
    receiver.close()


@pytest.mark.parametrize('call', ['Receiver("/cmd_vel", TWIST, sys.argv[1]).receive(60)',
                                  'Sender("/cmd_vel", TWIST, sys.argv[2]).wait_ready(60)'])
def test_ctrl_c_stops_long_waits(world, call):
    pair = world()
    code = f'import sys\nfrom ros2_pqc_fast import TWIST, Receiver, Sender\nprint("ready", flush=True)\n{call}\n'
    waiting = subprocess.Popen([sys.executable, '-c', code, str(pair.robot / 'fast.yaml'),
                                str(pair.commander / 'fast.yaml')], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True)
    try:
        assert waiting.stdout.readline() == 'ready\n'
        time.sleep(0.5)
        waiting.send_signal(signal.SIGINT)
        assert 'KeyboardInterrupt' in waiting.communicate(timeout=3)[1]
    finally:
        waiting.kill()
        waiting.wait()
