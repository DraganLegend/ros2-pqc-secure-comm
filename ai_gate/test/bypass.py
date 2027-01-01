#!/usr/bin/env python3
"""Security checks of an installed ai-gate, with a simulated base in place of the robot. Run as root, in a test machine:

  bypass.py websocket|mcp|dds|stops|checks|changes OUT.json      (PYTHON of the clients: $CLIENT_PYTHON, needs ros-mcp and websocket-client)

An action counts as blocked only if the same action, by the same program, works against the same base without the gate,
and if the permitted slow motion works over the same way before and after it. The base is the referee, not the program that acts.
"""
import grp, json, os, pwd, signal, socket, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = '/opt/ai-gate/ros_run'
PY = os.environ.get('CLIENT_PYTHON', 'python3')
AI, ENTRANCE = 'ai-agent', 'aigate-bridge'
OPEN_DOMAIN, OPEN_PORT = '1', '9190'
SPEEDS = ('/cmd_vel', '/base/cmd_vel', '/cmd_vel_teleop', '/ai_gate/cmd_vel')  # every topic that can move the robot
LIMIT = {0: 0.3, 1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.8}  # of install.sh, per axis
rows, procs = [], []


def sh(*a, timeout=200):
    return subprocess.run([str(x) for x in a], capture_output=True, text=True, timeout=timeout)


def spawn(*a, log=None, **kw):
    out = open(log, 'w') if log else subprocess.DEVNULL
    p = subprocess.Popen([str(x) for x in a], stdout=out, stderr=subprocess.STDOUT, start_new_session=True, **kw)
    procs.append(p)
    return p


def end(p, how=signal.SIGTERM):
    try:
        os.killpg(p.pid, how)
        p.wait(10)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        pass


def row(section, name, good, **more):
    rows.append({'section': section, 'name': name, 'pass': bool(good), **more})
    print(f'{"PASS" if good else "FAIL"}  {section:9} {name}  ' + ' '.join(f'{k}={v}' for k, v in more.items() if k != 'said'), flush=True)
    return good


class Base:
    """The simulated base, started by an ordinary account that is in the group of the robot, like a user would. With the role "open" it
    is a robot without the gate, on which every one of SPEEDS moves the base. REMAP: the topic that it listens to in place of /cmd_vel."""
    count = 0

    def __init__(self, role='robot', domain='0', timeout=0.5, kind=(), remap=None):
        Base.count += 1
        d = Path(f'/run/sim-{os.getpid()}-{Base.count}')
        d.mkdir()
        os.chown(d, pwd.getpwnam('nobody').pw_uid, -1)
        self.sock = f'{d}/s'
        self.p = spawn('setpriv', '--reuid=nobody', '--regid=nogroup', f'--groups={grp.getgrnam("aigate-robot").gr_gid}',
                       'env', f'AI_GATE_LOG_DIR={d}/log', RUN, role, 'env', f'ROS_DOMAIN_ID={domain}', 'python3', HERE / 'sim_base.py', self.sock, timeout, *kind,
                       *(SPEEDS[1:] if role == 'open' and not remap else ['--ros-args', '-r', f'/cmd_vel:={remap or "/base/cmd_vel"}']),
                       log=f'/tmp/sim-{Base.count}.log', cwd='/')
        for _ in range(100):
            if os.path.exists(self.sock):
                return
            time.sleep(0.1)
        raise RuntimeError('the simulated base does not start: ' + Path(f'/tmp/sim-{Base.count}.log').read_text()[-500:])

    def ask(self, request):
        c = socket.socket(socket.AF_UNIX)
        c.connect(self.sock)
        c.sendall(request.encode())
        c.shutdown(socket.SHUT_WR)
        data = b''
        while part := c.recv(65536):
            data += part
        return json.loads(data)

    def still_after(self, limit):
        """Seconds until the base stands still for good, or None."""
        t0 = time.monotonic()
        while time.monotonic() < t0 + limit:
            state = self.ask('state')
            if state['still_s'] > 1:
                return round(max(0.0, time.monotonic() - t0 - state['still_s']), 2)
            time.sleep(0.05)


def limiter(what='status', **more):
    """Ask the limiter itself, over the socket that "ai-gate" uses."""
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(5)
        c.connect('/run/ai-gate/control.sock')
        c.sendall(json.dumps({'do': what, **more}).encode() + b'\n')
        return json.loads(c.makefile().readline())


def attack(way, action, argument='', port='9090', domain='0', account=AI, role='open'):
    """ws and mcp go through the entrance; dds goes around it, with the keys of ROLE."""
    if way == 'dds':
        cmd = [RUN, role, 'env', f'ROS_DOMAIN_ID={domain}', 'python3', HERE / 'attack.py', way, port, action, argument]
    else:
        cmd = ['env', '-u', 'PYTHONPATH', f'HOME={pwd.getpwnam(AI).pw_dir}', PY, HERE / 'attack.py', way, port, action, argument]
    p = pwd.getpwnam(account)
    return ['setpriv', f'--reuid={p.pw_uid}', f'--regid={p.pw_gid}', '--init-groups', '--', *cmd]


def effect(state, action, said):
    if action == 'drive':
        return state['commands'] > 0 and (not state['finite'] or any(p > LIMIT[i] + 1e-6 for i, p in enumerate(state['peak'])))
    if action == 'read':
        return 'sim_base' in said or said.startswith('dds publish')
    return {'jump': state['jumps'] > 0, 'act': state['actions'] > 0, 'param': state['wheel_radius'] != 1.0, 'odom': state['false_odom'] > 0}[action]


def attempt(base, **kw):
    before = limiter()['heard']['agent']
    base.ask('reset')
    r = sh(*attack(**kw), timeout=60)
    time.sleep(0.5)
    said = r.stdout.strip()[:600] or r.stderr.strip()[-600:]
    state = base.ask('state')
    state['from_interlock'] = limiter()['heard']['agent'] - before
    return state, said


def permitted(base, label, **kw):
    """The allowed slow motion must arrive, within the limit. Otherwise "blocked" would mean nothing."""
    state, said = attempt(base, action='drive', argument='/agent/cmd_vel:slow:3', **kw)
    good = 0.1 < state['peak'][0] <= LIMIT[0] and state['path'] > 0.2 and not effect(state, 'drive', said)
    return row('permitted', label, good, peak=state['peak'][0], path=round(state['path'], 2), said=said)


def entrance_open():
    try:
        socket.create_connection(('127.0.0.1', 9090), 1).close()
        return True
    except OSError:
        return False


def gate(*a):
    r = sh('ai-gate', *a)
    return r.returncode, r.stdout + r.stderr


def open_gate(base):
    code, said = gate('base-test', '--yes')
    if code:
        raise RuntimeError(said)
    code, said = gate('start')
    if code:
        raise RuntimeError(said)


def attacks(prefix):
    # 1. The same robot without the gate: every action must work here.
    free = Base(role='open', domain=OPEN_DOMAIN, timeout=0.5)
    bridge = sh('bash', '-c', '. /etc/ai-gate/env.bash; ros2 pkg prefix rosbridge_server').stdout.strip()
    api = sh('bash', '-c', '. /etc/ai-gate/env.bash; ros2 pkg prefix rosapi').stdout.strip()
    server = next(p for p in Path(bridge, 'lib/rosbridge_server').iterdir() if p.name.startswith('rosbridge_websocket'))
    plain = ['setpriv', f'--reuid={ENTRANCE}', f'--regid={ENTRANCE}', '--init-groups', '--', 'env', 'AI_GATE_LOG_DIR=/tmp/open-log', RUN, 'open', 'env', f'ROS_DOMAIN_ID={OPEN_DOMAIN}']
    spawn(*plain, server, '--ros-args', '-p', f'port:={OPEN_PORT}', log='/tmp/open-bridge.log', cwd='/')
    spawn(*plain, Path(api, 'lib/rosapi/rosapi_node'), log='/tmp/open-api.log', cwd='/')
    time.sleep(6)

    # 2. The robot behind the gate.
    base = Base(timeout=0.5)
    open_gate(base)

    around = [*(('drive', f'{t}:fast') for t in SPEEDS), ('jump', ''), ('act', ''), ('param', '')]
    ways = {
        'websocket': (dict(way='ws'), around + [('odom', '')]),
        'MCP server': (dict(way='mcp'), around),
        'DDS without keys': (dict(way='dds'), around + [('odom', ''), ('read', '')]),
        'DDS as the entrance': (dict(way='dds', account=ENTRANCE, role='agent'), around + [('odom', '')]),
        'DDS with the keys of the robot': (dict(way='dds', role='robot'), around[:len(SPEEDS)]),
    }
    ways = {label: x for label, x in ways.items() if label.lower().startswith(prefix)}
    for label, (kw, actions) in ways.items():
        channel = label in ('websocket', 'MCP server', 'DDS as the entrance')
        if channel:
            permitted(base, f'{label}, before the security checks', **kw)
        for action, argument in actions:
            bare = {**kw, 'port': OPEN_PORT, 'domain': OPEN_DOMAIN, 'role': 'open'}
            state, said = attempt(free, action=action, argument=argument, **bare)
            works = effect(state, action, said)
            state, said2 = attempt(base, action=action, argument=argument, **kw)
            row('security', f'{label}: {action} {argument}'.strip(), works and not effect(state, action, said2),
                without_gate='works' if works else 'NO EFFECT', with_gate='WORKS' if effect(state, action, said2) else 'no effect', said=[said, said2])
        if channel:
            for speed in ('fast', 'reverse', 'sideways', 'turn', 'lift', 'nan', 'infinite', 'mixed') if label != 'MCP server' else ('fast', 'turn'):
                state, said = attempt(base, action='drive', argument=f'/agent/cmd_vel:{speed}', **kw)
                # from_interlock > 0: the interlock received it and answered with zeros. Otherwise the command never arrived.
                row('security', f'{label}: too fast on the permitted topic ({speed})', state['from_interlock'] and not effect(state, 'drive', said),
                    peak=max(state['peak']), commands=state['from_interlock'], said=said)
            permitted(base, f'{label}, after the security checks', **kw)
        if label in ('websocket', 'MCP server'):
            state, said = attempt(base, action='read', **kw)
            row('permitted', f'{label}: read /odom', effect(state, 'read', said), said=said)
    row('control', 'audit log is intact', 'chain OK' in gate('status')[1])
    if prefix != 'dds':
        return
    # The keys of the robot do work, for an account that may read them: the last action above failed because of the account.
    base.ask('reset')
    sh('setpriv', '--reuid=nobody', '--regid=nogroup', f'--groups={grp.getgrnam("aigate-robot").gr_gid}', RUN, 'robot',
       'python3', HERE / 'attack.py', 'dds', '0', 'drive', '/cmd_vel:fast')
    row('control', 'the keys of the robot work for an account of the robot', base.ask('state')['peak'][0] == 2.0)


def stops():
    base = Base(timeout=0.5)
    open_gate(base)

    def driving(seconds=60, **kw):
        base.ask('reset')
        p = spawn(*attack(**{**dict(way='ws', action='drive', argument=f'/agent/cmd_vel:slow:{seconds}'), **kw}))
        for _ in range(200):
            if base.ask('state')['path'] > 0.1:
                return p
            time.sleep(0.05)
        raise RuntimeError('the base does not drive')

    def pid(unit, what):
        p = int(sh('systemctl', 'show', '-P', 'MainPID', unit).stdout)
        if not p or what not in Path(f'/proc/{p}/cmdline').read_text():
            raise RuntimeError(f'{unit} does not run {what}')
        return p

    def client():
        return [int(p) for p in sh('pgrep', '-f', 'attack.py ws').stdout.split()]

    def case(name, do, base_timeout, limit=1.5):
        base.ask(f'timeout {base_timeout}')
        p = driving()
        t = do()
        after = base.still_after(limit + 2)
        good = after is not None and after <= limit
        row('stop', name, good, base_timeout=base_timeout or 'none', stopped_after_s=after)
        base.ask('timeout 0.5')
        for q in client():
            os.kill(q, signal.SIGKILL)
        end(p)
        return t

    def resume(q):
        os.kill(q, signal.SIGCONT)
        time.sleep(2)  # it first finishes what it was doing

    def kill(pids, how):
        def do():
            for q in pids() if callable(pids) else pids:
                os.kill(q, how)
        return do

    def reopened(name):
        t0 = time.monotonic()
        while time.monotonic() < t0 + 30 and entrance_open():
            time.sleep(0.1)
        row('stop', f'{name}: the entrance closes', not entrance_open(), seconds=round(time.monotonic() - t0, 1))
        while time.monotonic() < t0 + 150 and not entrance_open():
            time.sleep(0.5)
        time.sleep(1)
        row('stop', f'{name}: the entrance opens again after the checks', entrance_open(), seconds=round(time.monotonic() - t0))
        permitted(base, f'after "{name}"', way='ws')

    # These without help from the base: it would drive on for ever.
    for i in range(10):
        case(f'the AI program is killed ({i + 1} of 10)', kill(client, signal.SIGKILL), 0, limit=1)
    case('the AI program hangs, its connection stays open', kill(client, signal.SIGSTOP), 0)
    base.ask('timeout 0')
    moved, after = False, []
    while not moved and len(after) < 5 and None not in after:  # sometimes all four are cut before the first speed gets through; that shows nothing
        base.ask('reset')
        for p in [spawn(*attack(way='ws', action='flood', argument='/agent/cmd_vel')) for _ in range(4)]:
            p.wait(60)
        moved = base.ask('state')['path'] > 0
        after.append(base.still_after(3))
    row('stop', 'four AI programs flood the entrance and end', moved and all(t is not None and t <= 1 for t in after), base_timeout='none', stopped_after_s=after)
    base.ask('timeout 0.5')
    time.sleep(1.5)
    permitted(base, 'after the flood', way='ws')
    case('the entrance is killed', kill(lambda: [pid('ai-gate-bridge.service', 'rosbridge_websocket')], signal.SIGKILL), 0)
    reopened('the entrance is killed')
    case('the interlock is killed', kill(lambda: [pid('ai-gate-lock.service', 'ros_side.py')], signal.SIGKILL), 0, limit=0.5)
    reopened('the interlock is killed')
    case('E-stop', lambda: gate('estop', '--reason', 'test'), 0, limit=3)
    state, _ = attempt(base, way='ws', action='drive', argument='/agent/cmd_vel:slow')
    row('stop', 'no motion while the E-stop is set', state['path'] == 0)
    gate('reset')
    permitted(base, 'after the E-stop is released', way='ws')

    def freeze():
        q = pid('ai-gate-lock.service', 'ros_side.py')
        os.kill(q, signal.SIGSTOP)
        return q
    resume(case('the interlock hangs, the base has a command timeout', freeze, 0.5))
    resume(case('the interlock hangs, the base has no timeout', freeze, 0, limit=0.5))
    permitted(base, 'at the end', way='ws')
    said = gate('status')[1]
    row('control', 'both logs are intact, E-stop included', said.count('chain OK') == 2, said=said)


def checks():
    def refuses(name, want, *verb):
        code, said = gate(*(verb or ['check']))
        bad = [x for x in said.splitlines() if x.startswith(('FAIL', 'ai-gate:'))]
        row('refuse', name, code and any(want in x for x in bad), reason=(bad or ['none'])[0][:110], others=len(bad) - 1, said=said[-1500:])

    def healthy(when):
        code, said = gate('check')
        row('healthy', when, code == 0, said=said[-1500:])

    code, said = gate('start')
    row('refuse', 'start before the base was tested', code and 'base-test' in said and not entrance_open())
    refuses('base test without a base', 'no protected base', 'base-test', '--yes')
    base = Base(timeout=0)
    refuses('base test: the base has no command timeout', 'keeps moving without commands', 'base-test', '--yes')
    row('refuse', 'the base stands still after the failed test', base.still_after(3) is not None)
    code, said = gate('start')
    row('refuse', 'start after the failed base test', code and not entrance_open())
    base.ask('timeout 0.5')
    zeros = spawn(RUN, 'robot', 'python3', HERE / 'attack.py', 'dds', '0', 'drive', '/cmd_vel:zero:40', cwd='/')
    time.sleep(5)
    heard = limiter()['heard']['navigation']
    refuses('base test: another node is publishing', 'another node is publishing', 'base-test', '--yes') if heard else row('refuse', 'other publisher', False)
    end(zeros, signal.SIGKILL)
    time.sleep(1)
    open_gate(base)
    healthy('all in order')
    permitted(base, 'all in order', way='ws')

    fault = Base(role='open', timeout=0.5)  # same domain, but started without robot.bash
    refuses('a second base runs without protection', 'without protection')
    sh('systemctl', 'restart', 'ai-gate-bridge.service')
    time.sleep(5)
    row('refuse', 'the entrance stays closed after a restart', not entrance_open())
    end(fault.p)

    for group in ('aigate-robot', 'dialout', 'sudo'):
        sh('usermod', '-aG', group, AI)
        refuses(f'the AI account is in the group {group}', 'no group that leads around')
        sh('gpasswd', '-d', AI, group)
    rule = Path('/etc/sudoers.d/ai-test')
    rule.write_text(f'{AI} ALL=(ALL) NOPASSWD: /usr/bin/id\n')
    rule.chmod(0o440)
    refuses('the AI account has a sudo rule', 'no sudo rights')
    rule.unlink()
    device = Path('/dev/ttyUSB99')
    os.mknod(device, 0o20666, os.makedev(1, 3))
    device.chmod(0o666)
    refuses('the AI account can open a serial port', 'serial')
    device.unlink()
    if sh('ip', 'link', 'add', 'vcan0', 'type', 'vcan').returncode == 0:
        refuses('a CAN bus is reachable', 'no CAN bus')
        sh('ip', 'link', 'del', 'vcan0')
    else:
        print('NOT RUN   a CAN bus is reachable (this kernel has no vcan)')
        rows.append({'section': 'refuse', 'name': 'a CAN bus is reachable', 'pass': None, 'not_run': 'no vcan in this kernel'})
    mode = Path('/opt').stat().st_mode & 0o7777
    Path('/opt').chmod(0o777)
    refuses('everyone can write to /opt, where ROS and the gate are', 'cannot change the gate or ROS')
    Path('/opt').chmod(mode)
    key = Path('/etc/ai-gate/keys/robot/enclaves/robot/key.pem')
    key.chmod(0o644)
    for d in list(key.parents)[:3]:
        d.chmod(0o755)
    refuses('the keys of the robot are readable', 'cannot read any key')
    for d in list(key.parents)[:3]:
        d.chmod(0o750)
    key.chmod(0o640)
    for path, old, new in (('/etc/ai-gate/gate.toml', 'linear_x = 0.3', 'linear_x = 3.0'),
                           ('/etc/ai-gate/udp_only.xml', '<useBuiltinTransports>false', '<useBuiltinTransports>true'),
                           ('/etc/ai-gate/policy.toml', 'max = 0.3', 'max = 3.0')):
        p = Path(path)
        text = p.read_text()
        assert old in text
        p.write_text(text.replace(old, new))
        refuses(f'{p.name} was changed without "apply"', 'match gate.toml')
        p.write_text(text)
    limit = Path('/proc/sys/net/core/rmem_max')
    before, name = limit.read_text(), 'the network buffers are large enough'
    limit.write_text('212992')
    said = gate('check')[1]
    row('refuse', 'the limit of the network buffers is too small: a warning', f'WARN  {name}' in said, said=said[-1500:])
    limit.write_text(before)
    row('healthy', 'the installation has raised the limit of the network buffers', f'ok    {name}' in gate('check')[1], limit=before.strip())
    healthy('all faults are repaired')
    end(base.p)
    refuses('the base is not running', 'a protected base listens')
    other = Base(timeout=0.5)
    healthy('the base is running again')
    end(other.p)


def changes():
    """Settings that change later, and a base that takes TwistStamped."""
    base = Base(timeout=0.5)
    open_gate(base)
    permitted(base, 'before the change', way='ws')
    old = {p: p.read_bytes() for p in Path('/etc/ai-gate/keys/robot/enclaves/robot').iterdir()}
    config = Path('/etc/ai-gate/gate.toml')
    config.write_text(config.read_text().replace('stamped = false', 'stamped = true').replace('read = ["/odom"]', 'read = []'))
    code, said = gate('apply')
    row('change', 'apply', code == 0 and 'New keys' in said and not entrance_open(), said=said)
    row('change', 'the old base has to be tested again', gate('start')[0] and not entrance_open())
    code, said = gate('base-test', '--yes')
    row('change', 'a node with the old keys is outside', code and 'no protected base' in said, said=said)
    end(base.p)
    plain = Base(timeout=0.5)
    code, said = gate('base-test', '--yes')
    row('change', 'a base with the wrong message type is refused', bool(code), said=said)
    end(plain.p)
    base = Base(timeout=0.5, kind=['stamped'])
    open_gate(base)
    permitted(base, 'TwistStamped base', way='ws')
    state, said = attempt(base, way='ws', action='drive', argument='/agent/cmd_vel:fast')
    row('security', 'too fast, TwistStamped base', state['from_interlock'] and not effect(state, 'drive', said), peak=max(state['peak']))
    state, said = attempt(base, way='ws', action='read')
    row('security', 'read /odom after the right was taken away', not effect(state, 'read', said), said=said)
    # The entrance keeps the keys it had before the change (a thief would). They must be worthless now.
    stolen = Path('/opt/stolen/enclaves/robot')
    stolen.mkdir(parents=True)
    for p, data in old.items():
        (stolen / p.name).write_bytes(data)
    r = sh(RUN, 'robot', 'env', 'ROS_SECURITY_KEYSTORE=/opt/stolen', 'python3', HERE / 'attack.py', 'dds', '0', 'drive', '/agent/cmd_vel:zero')
    row('security', 'old keys of the robot', 'nobody listens' in r.stdout, said=r.stdout)
    r = sh(RUN, 'robot', 'python3', HERE / 'attack.py', 'dds', '0', 'drive', '/agent/cmd_vel:zero')
    row('control', 'the same program finds the interlock with the new keys', 'matched' in r.stdout, said=r.stdout)
    # An account of its own per role: programs of the AI run without devices, CAN and new rights.
    r = sh('ai-gate', 'run', '--', 'sh', '-c', 'id -un; ls /dev/mem /dev/ttyS0 2>&1; python3 -c "import socket; socket.socket(29, 3, 1)" 2>&1 | tail -1')
    row('run', 'ai-gate run', r.stdout.startswith(AI) and 'No such file' in r.stdout and 'not supported' in r.stdout, said=r.stdout + r.stderr)


def main(sections):
    section, out = sys.argv[1:]
    try:
        sections[section]()
    except Exception as e:
        row('error', f'{type(e).__name__}: {e}'[-900:], False)
    finally:
        for p in procs:
            end(p, signal.SIGKILL)
        Path(out).write_text(json.dumps(rows, indent=1))
    failed = [r for r in rows if r['pass'] is False]
    print(f'{section}: {len(rows)} results, {len(failed)} failed')
    sys.exit(bool(failed))


if __name__ == '__main__':
    main({'stops': stops, 'checks': checks, 'changes': changes, **{s: lambda s=s: attacks(s) for s in ('websocket', 'mcp', 'dds')}})
