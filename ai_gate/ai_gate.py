#!/usr/bin/env python3
"""ai-gate: let an AI drive a ROS 2 robot slowly, and nothing else.

Puts existing parts together: SROS2 (who may use which topic), rosbridge (the entrance for the AI) and mcm-agent-interlock
(speed limits, stop without commands, audit log). The last step before the base is limiter.py: a person always comes first there, and
nothing drives on when a part before it hangs. This tool writes the settings, keeps keys and accounts apart, and does not open the
entrance until the checks pass.
"""
import argparse, contextlib, glob, grp, hashlib, json, os, pwd, re, shlex, shutil, signal, socket, stat, subprocess, sys, tempfile, time, tomllib
from pathlib import Path

ETC, OPT, VAR = Path('/etc/ai-gate'), Path('/opt/ai-gate'), Path('/var/lib/ai-gate')
CONFIG, BASE_TEST, KEYS = ETC / 'gate.toml', ETC / 'base-test.json', ETC / 'keys'
UNITS = Path('/etc/systemd/system')
LOCK, BRIDGE, LIMITER, CONTROL = 'ai-gate-lock.service', 'ai-gate-bridge.service', 'ai-gate-limiter.service', 'ai-gate-limiter.socket'
SOCKET, LIMITER_NODE = Path('/run/ai-gate/control.sock'), '/ai_gate_limiter'
INTERLOCK = '1.1.0'
ACCOUNT = {'agent': 'aigate-bridge', 'lock': 'aigate-lock', 'limiter': 'aigate-limiter'}  # system accounts of the services
GROUP = {**ACCOUNT, 'robot': 'aigate-robot'}  # who may read the keys of a role
TOPIC = re.compile(r'(/[A-Za-z_][A-Za-z0-9_]*)+')
# Groups that reach the motors, the keys or root without passing the gate.
DANGEROUS = {*GROUP.values(), 'root', 'sudo', 'wheel', 'admin', 'docker', 'lxd', 'libvirt', 'disk', 'shadow', 'kmem', 'dialout', 'uucp',
             'plugdev', 'i2c', 'spi', 'gpio', 'input'}
DEVICES = ('/dev/ttyUSB*', '/dev/ttyACM*', '/dev/ttyAMA*', '/dev/ttyTHS*', '/dev/ttyS*', '/dev/i2c-*', '/dev/spidev*', '/dev/gpiochip*',
           '/dev/bus/usb/*/*', '/run/docker.sock', '/run/containerd/containerd.sock')
INTERLOCK_OUT = '/ai_gate/cmd_vel'  # from the interlock to the limiter
AI_CAN = 280  # ARPHRD_CAN
BUFFER = 4194304  # bytes that may wait for a program to read them; the same as in udp_only.xml, which says why
BUFFER_LIMIT, BUFFER_FILE = Path('/proc/sys/net/core/rmem_max'), Path('/etc/sysctl.d/10-ai-gate.conf')  # 10: a file of the owner comes later and counts


class Problem(Exception):
    pass


def sh(*args, check=True, timeout=120, **kw):
    r = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout, **kw)
    if check and r.returncode:
        raise Problem(f'{shlex.join(map(str, args))}\n{(r.stdout + r.stderr).strip()}')
    return r


def become(account):
    p = pwd.getpwnam(account)
    return ['setpriv', f'--reuid={p.pw_uid}', f'--regid={p.pw_gid}', '--init-groups', '--']


def ros(role, *args, account=None, timeout=90):
    """Run a verb of ros_side.py as one role, and as one operating system account."""
    r = sh(*(become(account) if account else []), OPT / 'ros_run', role, 'python3', OPT / 'ros_side.py', *args, check=False, timeout=timeout, cwd='/', stdin=subprocess.DEVNULL)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise Problem(f'{args[0]} as {role} failed: {(r.stderr or r.stdout).strip()[-400:]}') from None


# ---------------------------------------------------------------- settings

DEFAULT = {
    'robot': {'cmd_vel': '/cmd_vel', 'base_cmd_vel': '/base/cmd_vel', 'stamped': False, 'odom': '/odom', 'domain_id': 0, 'setup': ['/opt/ros/jazzy/setup.bash']},
    'teleop': {'cmd_vel': '/cmd_vel_teleop', 'idle_zeros': False},
    'limiter': {'way_is_free': '', 'other_listeners': []},
    'limits': {'linear_x': 0.3, 'linear_y': 0.0, 'angular_z': 0.8, 'timeout_s': 0.5, 'base_stop_s': 1.0},
    'ai': {'account': 'ai-agent', 'read': [], 'listen': '127.0.0.1', 'port': 9090},
}


def load():
    try:
        return validate(tomllib.loads(CONFIG.read_text()))
    except FileNotFoundError:
        raise Problem(f'{CONFIG} does not exist; run install.sh') from None
    except tomllib.TOMLDecodeError as e:
        raise Problem(f'{CONFIG}: {e}') from None


def validate(c):
    for section, keys in DEFAULT.items():
        if set(c.get(section, {})) != set(keys):
            raise Problem(f'{CONFIG}: [{section}] must have exactly the keys {", ".join(keys)}')
        for k, default in keys.items():
            v = c[section][k]
            good = (type(v) in (int, float) and 0 <= v < 100) if type(default) is float else type(v) is type(default)
            if not good:
                raise Problem(f'{CONFIG}: {section}.{k} = {v!r} is not valid')
    if extra := set(c) - set(DEFAULT):
        raise Problem(f'{CONFIG}: unknown section {sorted(extra)}')
    robot, limits, ai, limiter = c['robot'], c['limits'], c['ai'], c['limiter']
    speeds = [robot['cmd_vel'], robot['base_cmd_vel'], c['teleop']['cmd_vel'], INTERLOCK_OUT, *filter(None, [limiter['way_is_free']])]
    for t in (*speeds, robot['odom'], *ai['read'], *limiter['other_listeners']):
        if not isinstance(t, str) or not TOPIC.fullmatch(t):
            raise Problem(f'{CONFIG}: {t!r} is not an absolute name')
    if set(speeds) & set(ai['read']) or any(t.startswith('/agent/') for t in speeds):
        raise Problem(f'{CONFIG}: the topics that move the robot must not be readable by the AI or start with /agent/')
    if len(set(speeds + [robot['odom']])) <= len(speeds):
        raise Problem(f'{CONFIG}: cmd_vel, base_cmd_vel, teleop.cmd_vel, {INTERLOCK_OUT}, way_is_free and odom must all be different')
    if not limits['linear_x'] or not 0.1 <= limits['timeout_s'] <= 2 or not 0.1 <= limits['base_stop_s'] <= 5:
        raise Problem(f'{CONFIG}: linear_x must be above 0, timeout_s from 0.1 to 2, base_stop_s from 0.1 to 5')
    if not 0 <= robot['domain_id'] <= 101 or not 1024 <= ai['port'] <= 65535:
        raise Problem(f'{CONFIG}: domain_id must be from 0 to 101, port from 1024 to 65535')
    if not re.fullmatch(r'[0-9a-fA-F.:]+', ai['listen']) or not re.fullmatch(r'[a-z_][a-z0-9_-]*|', ai['account']):
        raise Problem(f'{CONFIG}: ai.listen must be an IP address, ai.account an account name (or empty: the AI runs on another computer)')
    for s in robot['setup']:
        if not isinstance(s, str) or not re.fullmatch(r'/[\w./+-]+', s) or not Path(s).is_file():
            raise Problem(f'{CONFIG}: robot.setup: {s!r} does not exist')
    return c


def to_toml(c):
    notes = {'robot': 'cmd_vel: output of the navigation. base_cmd_vel: what the base listens to. setup: provide the message types and rosbridge',
             'teleop': 'idle_zeros = true only for a device that also sends while nobody touches it',
             'limiter': 'way_is_free: std_msgs/Bool that must keep saying true, or the AI may not move; "" = not used. '
                        'other_listeners: nodes that may listen to cmd_vel too, for example "/rosbag2_recorder"',
             'limits': 'm/s, rad/s, seconds. base_stop_s: the base must stop by itself this soon after the last command',
             'ai': 'account: the local account that runs the AI; "" if it runs on another computer. read: topics that the AI may read'}
    return '# After a change: sudo ai-gate apply\n' + ''.join(
        f'\n[{s}]  # {notes[s]}\n' + ''.join(f'{k} = {json.dumps(v)}\n' for k, v in c[s].items()) for s in DEFAULT)


def policies(c, core=None):
    """SROS2: one identity per role, with no more than the role needs. `core`: for the mode "navigate", what nav_core.rights() says; the AI then
    sends requests and no speeds. "apply" does not use that yet."""
    agent_in, cmd, base, way = agent_topic(c), c['robot']['cmd_vel'], c['robot']['base_cmd_vel'], c['limiter']['way_is_free']

    def policy(enclave, node, publish, subscribe, call=()):
        def topics(kind, names):
            return f'<topics {kind}="ALLOW">' + ''.join(f'<topic>{t}</topic>' for t in names) + '</topics>' if names else ''
        own = '<services reply="ALLOW"><service>~/*</service></services>'
        own += '<services request="ALLOW">' + ''.join(f'<service>{t}</service>' for t in call) + '</services>' if call else ''
        return (f'<policy version="0.2.0"><enclaves><enclave path="/{enclave}"><profiles><profile ns="/" node="{node}">'
                f'{topics("publish", publish)}{topics("subscribe", subscribe)}{own}</profile></profiles></enclave></enclaves></policy>\n')
    everything = ('<policy version="0.2.0"><enclaves><enclave path="/robot"><profiles><profile ns="/" node="robot">'
                  f'<topics publish="DENY"><topic>{base}</topic></topics>'  # only the limiter talks to the base
                  '<topics publish="ALLOW" subscribe="ALLOW"><topic>*</topic></topics>'
                  '<services reply="ALLOW" request="ALLOW"><service>*</service></services>'
                  '<actions call="ALLOW" execute="ALLOW"><action>*</action></actions></profile></profiles></enclave></enclaves></policy>\n')
    # The entrance shares no topic with the robot except the ones listed in the settings: its housekeeping goes to /agent/*.
    into, out = (['/agent/request'], ['/agent/status']) if core else ([agent_in], [])
    return {'agent': policy('agent', 'rosbridge_websocket',
                            [*into, '/agent/parameter_events', '/agent/client_count', '/agent/connected_clients'],
                            [*c['ai']['read'], *out, '/agent/parameter_events']),
            **({'core': policy('core', 'ai_gate_core', *core)} if core else {}),
            'lock': policy('lock', 'agent_interlock', [INTERLOCK_OUT, '/parameter_events', '/rosout'], [agent_in, '/parameter_events']),
            'limiter': policy('limiter', 'ai_gate_limiter', [base, '/parameter_events'], [cmd, c['teleop']['cmd_vel'], INTERLOCK_OUT, *filter(None, [way])]),
            'robot': everything}


def agent_topic(c):
    return '/agent' + c['robot']['cmd_vel']


def render(c):
    """Every generated file except keys: path -> text."""
    robot, limits, ai = c['robot'], c['limits'], c['ai']
    params = ''.join(f'{k} = {{ type = "number", min = {-limits[k]}, max = {limits[k]} }}\n'
                     for k in ('linear_x', 'linear_y', 'angular_z') if limits[k])
    entrance = {'address': ai['listen'], 'port': ai['port'], 'max_message_size': 100000,
                'topics_pub_glob': f"['{agent_topic(c)}']", 'topics_sub_glob': str(ai['read'] or ['none']),
                'services_glob': "['none']", 'actions_glob': "['none']"}
    remap = ' '.join(f'-r {t}:=/agent{t}' for t in ('/parameter_events', '/client_count', '/connected_clients', '/rosout'))
    hard = ('NoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes\nPrivateDevices=yes\nProtectKernelTunables=yes\n'
            'ProtectControlGroups=yes\nRestrictSUIDSGID=yes\nCapabilityBoundingSet=\nRestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK\n'
            'UMask=0077\nEnvironment=AI_GATE_LOG_DIR=/tmp/ros\n')
    return {
        ETC / 'policy.toml': '# Generated from gate.toml by "ai-gate apply".\n[interlock]\nlockout_after = 0\n\n[tools.drive]\nclass = "actuate"\n'
            f'[tools.drive.params]\n{params}\n[ros2]\nagent = "ai"\nnode_name = "agent_interlock"\n\n[[ros2.velocity]]\ntool = "drive"\n'
            f'input = "{agent_topic(c)}"\noutput = "{INTERLOCK_OUT}"\noutput_stamped = {json.dumps(robot["stamped"])}\n'
            f'timeout_s = {limits["timeout_s"]}\nstop_hold_s = 0.5\ncheck_hz = 20\n',
        ETC / 'rosbridge.yaml': json.dumps({'rosbridge_websocket': {'ros__parameters': entrance}}, indent=1) + '\n',
        ETC / 'limiter.json': json.dumps({
            'navigate': False, 'stamped': robot['stamped'], 'idle_zeros': c['teleop']['idle_zeros'],
            'limits': [limits[k] for k in ('linear_x', 'linear_y', 'angular_z')],
            'topics': {'base': robot['base_cmd_vel'], 'teleop': c['teleop']['cmd_vel'], 'navigation': robot['cmd_vel'], 'agent': INTERLOCK_OUT,
                       'way': c['limiter']['way_is_free']}}, indent=1) + '\n',
        ETC / 'udp_only.xml': (OPT / 'udp_only.xml').read_text(),
        ETC / 'env.bash': '# Generated by "ai-gate apply". Sourced by ros_run and robot.bash.\n'
            + ''.join(f'. {shlex.quote(s)}\n' for s in robot['setup'])
            + f'export RMW_IMPLEMENTATION=rmw_fastrtps_cpp ROS_DOMAIN_ID={robot["domain_id"]} FASTRTPS_DEFAULT_PROFILES_FILE={ETC}/udp_only.xml\n'
            '# These would override the transport above.\n'
            'unset ROS_LOCALHOST_ONLY ROS_AUTOMATIC_DISCOVERY_RANGE FASTDDS_BUILTIN_TRANSPORTS FASTDDS_DEFAULT_PROFILES_FILE RMW_FASTRTPS_USE_QOS_FROM_XML\n'
            'if [ "$AI_GATE_ROLE" = open ]; then export ROS_SECURITY_ENABLE=false; else\n'
            f'  export ROS_SECURITY_ENABLE=true ROS_SECURITY_STRATEGY=Enforce ROS_SECURITY_KEYSTORE={KEYS}/$AI_GATE_ROLE '
            'ROS_SECURITY_ENCLAVE_OVERRIDE=/$AI_GATE_ROLE\nfi\nunset AI_GATE_ROLE\n',
        ETC / 'robot.bash': '# Source this before you start the nodes of the robot (driver, sensors, navigation, RViz).\n'
            f'if [ -r {KEYS}/robot/enclaves/robot/key.pem ]; then AI_GATE_ROLE=robot; . {ETC}/env.bash\n'
            f'else echo "ai-gate: $(id -un) may not use the keys of the robot. Run: sudo usermod -aG {GROUP["robot"]} $(id -un)   then log in again." >&2; false; fi\n',
        UNITS / CONTROL: f'[Unit]\nDescription=ai-gate: commands to the limiter\n\n[Socket]\nListenStream={SOCKET}\nSocketMode=0600\nDirectoryMode=0755\n\n'
            '[Install]\nWantedBy=sockets.target\n',
        # It runs always, also while the entrance is closed: the speeds of the robot's own nodes pass through it.
        UNITS / LIMITER: f'[Unit]\nDescription=ai-gate: the last step before the base\nRequires={CONTROL}\nAfter=network.target {CONTROL}\nStartLimitIntervalSec=0\n\n'
            f'[Service]\nUser={ACCOUNT["limiter"]}\nWorkingDirectory=/\n'
            f'ExecStart={OPT}/ros_run limiter python3 {OPT}/limiter.py {ETC}/limiter.json\n'
            f'Restart=always\nRestartSec=0.1\nTimeoutStopSec=5\nOOMScoreAdjust=-900\n{hard}'
            f'WatchdogSec={limits["base_stop_s"] + 10:g}\nWatchdogSignal=SIGKILL\nNotifyAccess=main\n\n'  # the base test freezes it for a while
            '[Install]\nWantedBy=multi-user.target\n',
        UNITS / LOCK: f'[Unit]\nDescription=ai-gate: speed limits and dead man\nAfter=network.target\nWants={BRIDGE}\nStartLimitIntervalSec=0\n\n'
            f'[Service]\nUser={ACCOUNT["lock"]}\nWorkingDirectory=/\nExecStartPre=+{OPT}/ai_gate.py check --static\n'
            f'ExecStart={OPT}/ros_run lock python3 {OPT}/ros_side.py interlock ros2 --policy {ETC}/policy.toml --audit {VAR}/audit.jsonl\n'
            f'Restart=always\nRestartSec=5\nTimeoutStartSec=120\nTimeoutStopSec=20\nStateDirectory=ai-gate\nStateDirectoryMode=0750\n{hard}\n'
            '[Install]\nWantedBy=multi-user.target\n',
        UNITS / BRIDGE: f'[Unit]\nDescription=ai-gate: entrance for the AI (rosbridge)\nBindsTo={LOCK}\nAfter={LOCK}\nStartLimitIntervalSec=0\n\n'
            f'[Service]\nUser={ACCOUNT["agent"]}\nWorkingDirectory=/\nExecStartPre=+{OPT}/ai_gate.py check\n'
            f'ExecStart={OPT}/ros_run agent python3 {OPT}/ros_side.py entrance {rosbridge(c)} --ros-args --disable-rosout-logs --params-file {ETC}/rosbridge.yaml {remap}\n'
            f'Restart=always\nRestartSec=15\nTimeoutStartSec=180\nTimeoutStopSec=10\n{hard}',
    }


def rosbridge(c):
    script = '; '.join(f'. {shlex.quote(s)}' for s in c['robot']['setup']) + '; ros2 pkg prefix rosbridge_server'
    prefix = sh('bash', '-c', script, check=False, env={'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': '/root'}).stdout.strip()
    exe = Path(prefix or '/nonexistent') / 'lib/rosbridge_server/rosbridge_websocket'
    exe = exe if exe.exists() else exe.with_suffix('.py')
    if not exe.exists():
        raise Problem('rosbridge_server not found: apt install ros-jazzy-rosbridge-server, or add its setup.bash to robot.setup')
    text = exe.read_text()
    if missing := [p for p in ('topics_pub_glob', 'topics_sub_glob', 'services_glob', 'actions_glob') if f'"{p}"' not in text]:
        raise Problem(f'{exe} is too old, it does not know {", ".join(missing)}. Version 2.7.1 was tested')
    return exe


# ---------------------------------------------------------------- apply


def put(path, text, mode=0o644, group='root'):
    """Replace a file in one step, so that nothing ever reads half of it."""
    tmp = path.with_name(path.name + '.new')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(text if isinstance(text, bytes) else text.encode())
    os.chown(tmp, 0, grp.getgrnam(group).gr_gid)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def key_stamp(c):
    return hashlib.sha256(json.dumps([policies(c), c['robot']['domain_id']]).encode()).hexdigest()


def make_keys(c):
    """New keys for all roles from a new authority. Its private key is not kept: a later change of the rights makes a new one,
    so that keys with the old rights are worthless."""
    with tempfile.TemporaryDirectory(prefix='ai-gate-', dir='/run') as tmp:
        ks = Path(tmp) / 'ks'
        setup = '; '.join(f'. {shlex.quote(s)}' for s in c['robot']['setup'])

        def security(*args):
            sh('bash', '-c', f'{setup}; exec "$@"', 'x', 'ros2', 'security', *args, cwd=tmp,
               env={'PATH': '/usr/bin:/bin', 'HOME': tmp, 'ROS_DOMAIN_ID': str(c['robot']['domain_id']), 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'})
        security('create_keystore', ks)
        for role, xml in policies(c).items():
            policy = Path(tmp) / f'{role}.xml'
            policy.write_text(xml)
            security('create_enclave', ks, f'/{role}')
            security('create_permission', ks, f'/{role}', policy)
        for role, group in GROUP.items():
            target = KEYS / role / 'enclaves' / role
            target.mkdir(parents=True, exist_ok=True)
            for d in (KEYS / role, target.parent, target):
                os.chown(d, 0, grp.getgrnam(group).gr_gid)
                d.chmod(0o750)
            for f in sorted((ks / 'enclaves' / role).iterdir()):
                put(target / f.name, f.read_bytes(), 0o640, group)
    put(KEYS / 'stamp', key_stamp(c) + '\n')


def ensure_accounts(c):
    for name in GROUP.values():
        try:
            grp.getgrnam(name)
        except KeyError:
            sh('groupadd', '--system', name)
    accounts = [(a, ['--system', '--no-create-home', '--shell', '/usr/sbin/nologin']) for a in ACCOUNT.values()]
    if c['ai']['account']:
        accounts.append((c['ai']['account'], ['--create-home', '--shell', '/bin/bash', '--user-group']))
    for name, options in accounts:
        try:
            pwd.getpwnam(name)
        except KeyError:
            group = ['--gid', name] if name in GROUP.values() else []
            sh('useradd', *options, *group, name)
            print(f'created the account {name}')


def raise_buffer_limit():
    """Now and after each start of the computer. Never lowers it."""
    if int(BUFFER_LIMIT.read_text()) < BUFFER:
        put(BUFFER_FILE, f'# ai-gate: see /etc/ai-gate/udp_only.xml\nnet.core.rmem_max = {BUFFER}\n')
        with contextlib.suppress(OSError):  # not allowed in some containers; "check" says it
            BUFFER_LIMIT.write_text(f'{BUFFER}\n')


def apply(args):
    c = load()
    ensure_accounts(c)
    files = render(c)  # fails before anything is stopped or changed
    sh('systemctl', 'stop', BRIDGE, LOCK, LIMITER, CONTROL, check=False)
    KEYS.mkdir(exist_ok=True)
    KEYS.chmod(0o755)
    VAR.mkdir(exist_ok=True)
    shutil.chown(VAR, ACCOUNT['lock'], GROUP['lock'])
    VAR.chmod(0o750)
    for path, text in files.items():
        put(path, text)
    raise_buffer_limit()
    if not (KEYS / 'stamp').exists() or (KEYS / 'stamp').read_text().strip() != key_stamp(c):
        make_keys(c)
        print('New keys. Restart every node of the robot now, with: . /etc/ai-gate/robot.bash')
    sh(OPT / 'ros_run', 'open', 'python3', '-m', 'agent_interlock.cli', 'ros2', '--check-only', '--policy', ETC / 'policy.toml')
    sh('systemctl', 'daemon-reload')
    sh('systemctl', 'enable', LOCK, LIMITER, CONTROL)
    sh('systemctl', 'start', CONTROL, LIMITER)
    print('Settings applied. The entrance for the AI is closed. Next: sudo ai-gate base-test, then sudo ai-gate start')


# ---------------------------------------------------------------- checks


class Report:
    def __init__(self):
        self.failed = 0

    def add(self, good, name, why='', warn=False):
        self.failed += not good and not warn
        print(f'{"ok  " if good else "WARN" if warn else "FAIL"}  {name}' + (f'\n      {why}' if why and not good else ''), flush=True)
        return good


def in_groups(account):
    p = pwd.getpwnam(account)
    return {grp.getgrgid(g).gr_name for g in os.getgrouplist(account, p.pw_gid)}


def may(account, how, path):
    """Can this account open the file? Asked in a child that takes its identity. It never executes anything as that account:
    the kernel then keeps other processes of the account from tampering with the answer."""
    p = pwd.getpwnam(account)
    child = os.fork()
    if child == 0:
        code = 2
        try:
            os.initgroups(account, p.pw_gid)
            os.setresgid(p.pw_gid, p.pw_gid, p.pw_gid)
            os.setresuid(p.pw_uid, p.pw_uid, p.pw_uid)
            code = 0 if os.access(path, how) else 1
        finally:
            os._exit(code)
    code = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
    if code == 2:
        raise Problem(f'cannot act as {account}')
    return code == 0


def check_account(r, c):
    """The local AI account must have no way to the motors except the entrance."""
    ai = c['ai']['account']
    if not ai:
        r.add(True, 'the AI runs on another computer (no local account to check)')
        return
    try:
        groups = in_groups(ai)
    except KeyError:
        r.add(False, f'account {ai}', 'does not exist; run: sudo ai-gate apply')
        return
    r.add(pwd.getpwnam(ai).pw_uid != 0 and not groups & DANGEROUS, f'{ai} is in no group that leads around the gate',
          f'it is in {", ".join(sorted(groups & DANGEROUS)) or "root"}. Remove it: sudo gpasswd -d {ai} GROUP')
    readable = may(ai, os.R_OK, ETC / 'udp_only.xml')  # shows that the test itself works
    keys = [str(p) for p in KEYS.glob('*/enclaves/*/key.pem') if may(ai, os.R_OK, p)]
    r.add(readable and not keys, f'{ai} cannot read any key', f'it can read {", ".join(keys)}' if keys else 'the test does not work')
    # Whoever can write to a directory can replace what is in it, so the directories above count too.
    ours = [OPT / 'ai_gate.py', SOCKET, UNITS / LIMITER, OPT / 'lib' / 'agent_interlock', CONFIG, BASE_TEST, KEYS / 'stamp', UNITS / LOCK, VAR / 'audit.jsonl',
            Path('/usr/local/bin/ai-gate'), Path('/usr/local/sbin'), Path('/usr/bin/python3'), *map(Path, c['robot']['setup'])]
    writable = sorted({str(d) for p in ours for q in (p, p.resolve()) for d in (q, *q.parents) if d.exists() and may(ai, os.W_OK, d)})
    r.add(not writable, f'{ai} cannot change the gate or ROS', f'it can write {", ".join(writable)}')
    if shutil.which('sudo'):
        rules = sh('sudo', '-l', '-U', ai, check=False, env={**os.environ, 'LC_ALL': 'C'})
        r.add('is not allowed to run sudo' in rules.stdout + rules.stderr, f'{ai} has no sudo rights', (rules.stdout + rules.stderr).strip()[-300:])
    devices = [d for pattern in DEVICES for d in glob.glob(pattern) if may(ai, os.W_OK, d)]
    r.add(not devices, f'{ai} cannot open serial, USB, I2C, SPI, GPIO or container devices', f'it can write {", ".join(devices[:5])}')
    can = [p.parent.name for p in Path('/sys/class/net').glob('*/type') if p.read_text().strip() == str(AI_CAN)]
    r.add(not can, 'no CAN bus that local accounts could write to',
          f'any local account can send frames on {", ".join(can)}, past the gate. Run the AI on another computer and set ai.account = ""')


def check_static(r, c):
    """What can be checked without the robot."""
    r.add(os.environ.get('ROS_DISTRO', 'jazzy') == 'jazzy' and Path('/opt/ros/jazzy').is_dir(), 'ROS 2 Jazzy', 'only Jazzy was tested')
    stale = []
    for path, text in render(c).items():
        if not path.exists() or path.read_text() != text:
            stale.append(str(path))
    if not (KEYS / 'stamp').exists() or (KEYS / 'stamp').read_text().strip() != key_stamp(c):
        stale.append(str(KEYS))
    r.add(not stale, 'the generated files match gate.toml (rights, limits, no shared memory)', f'{", ".join(stale)}: run sudo ai-gate apply')
    r.add(int(BUFFER_LIMIT.read_text()) >= BUFFER, 'the network buffers are large enough for nodes that start together',
          f'net.core.rmem_max is below {BUFFER}: now and then two nodes do not hear each other after a start, and the robot does not move. Run: sudo ai-gate apply. '
          'In a container, set it on the host', warn=True)
    version = OPT / 'lib/agent_interlock/_version.py'
    r.add(version.exists() and INTERLOCK in version.read_text(), f'mcm-agent-interlock {INTERLOCK}', 'run install.sh again')
    loose = []
    for path in [ETC, OPT, *ETC.rglob('*'), *OPT.rglob('*')]:
        s = path.lstat()
        if s.st_uid or s.st_mode & 0o022 and not stat.S_ISLNK(s.st_mode):
            loose.append(str(path))
    for role, group in GROUP.items():
        for path in (KEYS / role).rglob('key.pem'):
            s = path.stat()
            if s.st_mode & 0o007 or s.st_gid != grp.getgrnam(group).gr_gid:
                loose.append(str(path))
    r.add(not loose, 'files of the gate belong to root, keys are readable by their role only', ', '.join(loose[:5]))
    check_account(r, c)
    r.add(c['ai']['listen'] in ('127.0.0.1', '::1'), f'the entrance listens on {c["ai"]["listen"]} only',
          'everyone who reaches this address can drive the robot within the limits: rosbridge has no login and no encryption. '
          'Better: listen on 127.0.0.1 and use an SSH tunnel', warn=True)
    if Path('/etc/ros2_pqc/current').exists():
        r.add(False, 'pqc_fleet', 'this host is also set up with pqc_fleet. Both on one host is not tested; nodes can use only one of them', warn=True)


def recorded_base_test(c):
    try:
        t = json.loads(BASE_TEST.read_text())
    except (OSError, ValueError):
        raise Problem('not done yet. Run: sudo ai-gate base-test') from None
    if t['robot'] != c['robot'] or t['limit'] > c['limits']['base_stop_s']:
        raise Problem('the settings of the robot have changed since the test. Run: sudo ai-gate base-test')
    return t


def check_base_record(r, c):
    try:
        t = recorded_base_test(c)
        r.add(True, f'the base stops by itself ({t["how"]}, {t["when"]})')
        if t['how'] != 'measured':
            r.add(False, 'base stop', 'confirmed by a person, not measured', warn=True)
        return t
    except Problem as e:
        r.add(False, 'the base stops by itself without commands', str(e))


def base_nodes(g, c):
    return sorted({n for n, _ in g[c['robot']['base_cmd_vel']]['subscribers'] if not n.startswith('/ai_gate_')})


def remap(c):
    return f'Start the driver of the base after ". /etc/ai-gate/robot.bash" and with: --ros-args -r {c["robot"]["cmd_vel"]}:={c["robot"]["base_cmd_vel"]}'


def check_live(r, c, test):
    """What the running robot looks like, for its own nodes, for strangers and for the entrance."""
    cmd, base, odom, teleop, way = c['robot']['cmd_vel'], c['robot']['base_cmd_vel'], c['robot']['odom'], c['teleop']['cmd_vel'], c['limiter']['way_is_free']
    kind = 'geometry_msgs/msg/Twist' + ('Stamped' if c['robot']['stamped'] else '')
    try:
        begin, idle = time.monotonic(), control('status')
    except Problem as e:
        r.add(False, 'the limiter runs', str(e))
        return
    r.add(True, 'the limiter runs')
    print(f'      listening to {teleop} until the end of the check; nobody may touch the teleop device', flush=True)
    speeds = [base, cmd, teleop, INTERLOCK_OUT]
    g = ros('robot', 'graph', 'subscribers', '20', *speeds, agent_topic(c), *filter(None, [way]))
    users = {t: {end: {n for n, _ in g[t][end]} for end in g[t]} for t in g}
    nodes = base_nodes(g, c)
    r.add(bool(nodes), f'a protected base listens on {base}', f'nothing does. {remap(c)}')
    sends = [n for n, _ in g[base]['publishers']]
    r.add(sends == [LIMITER_NODE], f'only the limiter publishes on {base}', f'publishers: {", ".join(sends) or "none"}')
    others = users[cmd]['subscribers'] - {LIMITER_NODE, *c['limiter']['other_listeners']}
    r.add(LIMITER_NODE in users[cmd]['subscribers'] and not others, f'only the limiter listens on {cmd}',
          f'so do {", ".join(sorted(others))}. If that is the base, it does not pass the limiter. {remap(c)}. If it only records or shows the speeds, '
          'add its name to limiter.other_listeners' if others else 'the limiter does not')
    want = {**dict.fromkeys(speeds, kind), **({way: 'std_msgs/msg/Bool'} if way else {})}
    wrong = sorted({f'{n} uses {t} on {topic}' for topic in want for end in g[topic].values() for n, t in end if t != want[topic]})
    r.add(not wrong, f'everything that moves the robot uses {kind}', f'{"; ".join(wrong)}. Such messages are lost without an error. Change the node, or robot.stamped')
    if test:
        gone = set(test['nodes']) - set(nodes)
        r.add(not gone, 'the base is the one that was tested', f'{", ".join(gone)} is gone, now: {", ".join(nodes) or "nothing"}. Run: sudo ai-gate base-test')
    r.add('/agent_interlock' in users[agent_topic(c)]['subscribers'] and '/agent_interlock' in users[INTERLOCK_OUT]['publishers'],
          'the interlock is running', f'sudo systemctl status {LOCK}')

    # As "nobody", not as the account of the AI: its other processes could tamper with ours.
    bait = subprocess.Popen([OPT / 'ros_run', 'open', 'python3', OPT / 'ros_side.py', 'canary', '25'], cwd='/', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        s = ros('open', 'stranger', '15', *speeds, odom, agent_topic(c), account='nobody')
    finally:
        bait.kill()
        bait.wait()
    r.add(s['canary'] and not s['visible'], 'no robot node runs without protection',
          f'a stranger can see {", ".join(s["visible"])}. A node was started without robot.bash, here or elsewhere in the network; the AI could command it directly'
          if s['visible'] else 'the test does not work: a stranger does not even see an open node')

    if c['ai']['read']:
        topic = c['ai']['read'][0]
        t = ros('robot', 'graph', 'publishers', '10', topic)[topic]['publishers']
        heard = bool(t) and ros('agent', 'listen', '15', 'rosbridge_websocket', topic, t[0][1], account=ACCOUNT['agent'])['received']
        r.add(heard, f'data of the robot reaches the account of the entrance ({topic})',
              'nothing publishes it' if not t else 'it is published but does not arrive. The node probably runs without robot.bash')
    m = ros('agent', 'may_publish', 'rosbridge_websocket', agent_topic(c), *speeds, odom, '/parameter_events', '/tf', account=ACCOUNT['agent'])
    r.add(m.pop(agent_topic(c)) and not any(m.values()), f'the entrance may publish {agent_topic(c)} and nothing else',
          f'it may publish {", ".join(t for t in m if m[t]) or "nothing at all"}')
    m = ros('robot', 'may_publish', 'ai_gate_check', base, cmd)
    r.add(m[cmd] and not m[base], f'the other nodes of the robot cannot publish on {base}', 'they can. Run: sudo ai-gate apply' if m[base] else 'the test does not work')

    time.sleep(max(0, begin + 5.5 - time.monotonic()))
    end = control('status')
    counted, messages = (end['heard'][k] - idle['heard'][k] for k in ('person', 'teleop'))
    if end['pid'] != idle['pid']:
        r.add(False, 'the limiter runs', f'it was restarted during the check: sudo journalctl -u {LIMITER}')
    elif c['teleop']['idle_zeros']:
        r.add(not counted, 'nobody uses the teleop device', f'speeds arrive on {teleop}. Let go of it. If nobody touches it, it is not a device for idle_zeros = true')
        r.add(messages, f'something sends zeros on {teleop}', 'nothing arrived, so the device is off, or idle_zeros should be false: with true, holding '
              'the enabling switch does not stop the AI', warn=True)
    else:
        r.add(not counted, 'the teleop device is silent while nobody uses it',
              f'{messages} messages on {teleop}. Let go of it. If it also sends while nobody touches it, set in {CONFIG}, [teleop]: idle_zeros = true')


def check(args):
    c, r = load(), Report()
    check_static(r, c)
    test = check_base_record(r, c)
    if not args.static:
        try:
            check_live(r, c, test)
        except (Problem, subprocess.TimeoutExpired) as e:
            r.add(False, 'check of the running robot', str(e))
    print(f'{r.failed} problem(s). The entrance for the AI stays closed.' if r.failed else 'All checks passed.')
    sys.exit(1 if r.failed else 0)


def base_test(args):
    c = load()
    robot, limit = c['robot'], c['limits']['base_stop_s']
    when = time.strftime('%Y-%m-%d %H:%M:%S %Z')
    with contextlib.suppress(FileNotFoundError):
        BASE_TEST.unlink()  # an old result does not survive a failed test
    sh('systemctl', 'stop', BRIDGE, LOCK, check=False)
    limiter = control('status')['pid']
    speed = round(min(0.1, c['limits']['linear_x']), 3)
    if args.confirm:
        how = f'confirmed by a person: {args.confirm}'
    else:
        if not args.yes:
            print(f'The robot will drive forward at {speed} m/s for 2 seconds, then the limiter is frozen, so that the base hears nothing more.\n'
                  f'If the base has no command timeout, it goes on for {limit + 1:g} more seconds. Keep 1 m free and a hand on the E-stop.')
            if input('Type "drive" to start: ').strip() != 'drive':
                raise Problem('not started')
        how = 'measured'
    nodes = base_nodes(ros('robot', 'graph', 'subscribers', '10', robot['base_cmd_vel']), c)
    if not nodes:
        raise Problem(f'no protected base listens on {robot["base_cmd_vel"]}. {remap(c)}')
    try:
        result = {} if args.confirm else ros('robot', 'base_test', robot['cmd_vel'], c['teleop']['cmd_vel'], robot['base_cmd_vel'],
                                             json.dumps(robot['stamped']), robot['odom'], speed, limit, limiter)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(limiter, signal.SIGCONT)  # it stays frozen if the test itself was killed
    if not args.confirm and not result['ok']:
        raise Problem('base test failed: ' + result['why'])
    put(BASE_TEST, json.dumps({'how': how, 'when': when, 'limit': limit, 'robot': robot, 'nodes': nodes, **result}, indent=1) + '\n')
    print('Recorded: ' + (f'the base stopped {result["stop_s"]} s after the last command.' if result else how) + ' Next: sudo ai-gate start')


# ---------------------------------------------------------------- everyday commands


def is_open(c):
    if sh('systemctl', 'is-active', BRIDGE, check=False).returncode:
        return False  # whoever listens on the port, it is not the gate
    try:
        socket.create_connection((c['ai']['listen'].replace('0.0.0.0', '127.0.0.1'), c['ai']['port']), 1).close()
        return True
    except OSError:
        return False


def start(args):
    c = load()
    r = Report()
    check_static(r, c)
    check_base_record(r, c)
    if r.failed:
        raise Problem('not started')
    before = control('status')
    sh('systemctl', 'restart', LOCK)
    print('checking the running robot, this takes up to a minute ...', flush=True)
    end = time.monotonic() + 100
    while time.monotonic() < end:
        if is_open(c):
            print(f'The entrance is open on {c["ai"]["listen"]}:{c["ai"]["port"]}. The AI publishes on {agent_topic(c)}.')
            return resume(args, blocks=before['blocks'], pid=before['pid'])  # not if a person has blocked the AI during the checks
        time.sleep(1)
    print(sh('journalctl', '-u', BRIDGE, '-n', '30', '-o', 'cat', '--no-pager', check=False).stdout)
    raise Problem('the entrance did not open; the reason is above. It opens by itself once the checks pass')


def stop(args):
    sh('systemctl', 'stop', BRIDGE, LOCK)
    print('The entrance is closed and the interlock has stopped. Teleop and the robot\'s own navigation still work.')


def control(what, **more):
    """One command to the limiter, and its answer."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(str(SOCKET))
            s.sendall(json.dumps({'do': what, **more}).encode() + b'\n')
            return json.loads(s.makefile().readline())
    except (OSError, ValueError):
        raise Problem(f'the limiter does not answer; then only the command timeout of the base stops the robot. sudo systemctl status {LIMITER}') from None


def interlock(*args):
    r = sh(*become(ACCOUNT['lock']), OPT / 'ros_run', 'lock', 'python3', '-m', 'agent_interlock.cli', *args, check=False, cwd='/')
    print((r.stdout + r.stderr).strip())
    return r.returncode


def record(what, args):
    """What people decide goes to a log of its own. It has the format of the interlock, and "ai-gate status" checks both."""
    code = 'import sys; from agent_interlock.audit import AuditLog; AuditLog(sys.argv[1]).event(sys.argv[2], operator=sys.argv[3], reason=sys.argv[4])'
    sh(*become(ACCOUNT['lock']), OPT / 'ros_run', 'lock', 'python3', '-c', code, VAR / 'operator.jsonl', what, args.who, getattr(args, 'reason', ''), cwd='/')


def block(args):
    """Stop the AI and keep it stopped. This is no emergency stop: a person with the teleop device and the robot's own navigation can still move the robot."""
    if args.verb == 'estop':
        print('"estop" is now called "block". It stops the AI only: teleop and the robot\'s own navigation can still move the robot.', file=sys.stderr)
    control('block', who=args.who, reason=args.reason)
    print('The AI is blocked until: sudo ai-gate resume')
    record('block', args)


def resume(args, **only_if):
    """Give the robot back to the AI, after "ai-gate block", after a person has used the teleop device, or after the limiter was restarted."""
    if args.verb == 'reset':
        print('"reset" is now called "resume".', file=sys.stderr)
    answer = control('resume', **only_if)
    if not answer['ok']:
        raise Problem(f'the AI stays blocked: {answer["error"]}. Then: sudo ai-gate resume')
    print('The AI may move the robot.')
    record('resume', args)


def status(args):
    c = load()
    for unit in (LIMITER, LOCK, BRIDGE):
        print(f'{unit}: {sh("systemctl", "is-active", unit, check=False).stdout.strip()}')
    print(f'entrance: {"open" if is_open(c) else "closed"}')
    try:
        a = control('status')
        print(f'AI: {"blocked: " + a["reason"] if a["blocked"] else "may move the robot"}\nthe base follows: {a["source"] or "nobody (zero)"}\n'
              f'limiter: longest time between two outputs {a["longest_gap_s"]} s, {a["gaps"]} pauses after which it dropped everything')
    except Problem as e:
        print(e)
    for log in (VAR / 'audit.jsonl', VAR / 'operator.jsonl'):
        if log.exists():
            print(f'{log}: ', end='', flush=True)
            interlock('verify-audit', log)


def run(args):
    """Start an AI program under its own account, without devices, CAN or root."""
    c = load()
    if not c['ai']['account'] or not args.command:
        raise Problem('usage: ai-gate run -- COMMAND   (needs ai.account in gate.toml)')
    home = pwd.getpwnam(c['ai']['account']).pw_dir
    os.execvp('systemd-run', ['systemd-run', '--quiet', '--collect', '--wait', '--pty' if sys.stdin.isatty() else '--pipe',
              f'--uid={c["ai"]["account"]}', f'--working-directory={home}', '-p', 'NoNewPrivileges=yes', '-p', 'PrivateDevices=yes',
              '-p', 'RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK', '-E', f'HOME={home}', '--', *args.command])


def mcp(args):
    c = load()
    print(json.dumps({'mcpServers': {'ros': {'command': 'uvx', 'args': ['ros-mcp@3.1.2']}}}, indent=2))
    limits = ', '.join(f'{k} up to {v}' for k, v in c['limits'].items() if k in ('linear_x', 'linear_y', 'angular_z') and v)
    print(f'\nTell the AI:\n  Connect to the robot at {c["ai"]["listen"]}, port {c["ai"]["port"]}.\n'
          f'  To move, publish geometry_msgs/msg/Twist on {agent_topic(c)}, 10 times per second; {limits}.\n'
          f'  The robot stops {c["limits"]["timeout_s"]} s after the last command and when a value is over its limit.\n'
          f'  You may read: {", ".join(c["ai"]["read"]) or "nothing"}. Lists of topics, services, actions and parameters are not available.')


def upgrade():
    """An older gate.toml does not have the settings of the limiter yet. Everything else in it stays."""
    old = tomllib.loads(CONFIG.read_text())
    new = {'robot': {**old.get('robot', {})}, 'teleop': old.get('teleop', DEFAULT['teleop']), 'limiter': old.get('limiter', DEFAULT['limiter'])}
    new['robot'].setdefault('base_cmd_vel', DEFAULT['robot']['base_cmd_vel'])
    if {**old, **new} == old:
        print(f'{CONFIG} exists and is kept')
        return
    put(CONFIG.with_suffix('.toml.old'), CONFIG.read_text())
    put(CONFIG, to_toml(validate({**old, **new})))
    print(f'{CONFIG} has new settings for the limiter; the old file is {CONFIG}.old. The base must now listen to {new["robot"]["base_cmd_vel"]}')


def init(args):
    """Write gate.toml from the options of install.sh. An existing file is kept."""
    if CONFIG.exists():
        return upgrade()
    c = json.loads(json.dumps(DEFAULT))
    c['robot'].update(cmd_vel=args.cmd_vel, base_cmd_vel=args.base_cmd_vel, stamped=args.stamped, odom=args.odom, domain_id=args.domain_id)
    c['robot']['setup'] += args.setup
    c['teleop'].update(cmd_vel=args.teleop, idle_zeros=args.teleop_idle_zeros)
    c['limits'].update(linear_x=args.max_linear, linear_y=args.max_lateral, angular_z=args.max_angular)
    c['ai'].update(account=args.ai_account, read=args.read if args.read is not None else [args.odom], listen=args.listen, port=args.port)
    put(CONFIG, to_toml(validate(c)))


def main():
    p = argparse.ArgumentParser(prog='ai-gate', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='verb', required=True)

    def verb(f, text, name=None):
        s = sub.add_parser(name or f.__name__, help=text, description=f.__doc__ or text)
        s.set_defaults(f=f)
        return s
    s = verb(init, 'write gate.toml (used by install.sh)')
    s.add_argument('--cmd-vel', default='/cmd_vel')
    s.add_argument('--base-cmd-vel', default='/base/cmd_vel', help='what the base listens to after its remap')
    s.add_argument('--teleop', default='/cmd_vel_teleop', help='topic of the teleop device')
    s.add_argument('--teleop-idle-zeros', action='store_true', help='the teleop device also sends while nobody touches it')
    s.add_argument('--stamped', action='store_true', help='the base takes TwistStamped')
    s.add_argument('--odom', default='/odom')
    s.add_argument('--domain-id', type=int, default=0)
    s.add_argument('--setup', action='append', default=[], help='another setup.bash, for example of your workspace')
    s.add_argument('--max-linear', type=float, default=0.3)
    s.add_argument('--max-lateral', type=float, default=0.0)
    s.add_argument('--max-angular', type=float, default=0.8)
    s.add_argument('--ai-account', default='ai-agent', help='local account for the AI; "" if it runs on another computer')
    s.add_argument('--read', action='append', help='a topic that the AI may read (default: odom)')
    s.add_argument('--listen', default='127.0.0.1')
    s.add_argument('--port', type=int, default=9090)
    verb(apply, 'write all settings and keys from gate.toml')
    s = verb(base_test, 'measure whether the base stops without commands (the robot moves)', 'base-test')
    s.add_argument('--yes', action='store_true', help='do not ask before the robot moves')
    s.add_argument('--confirm', metavar='REASON', help='do not measure; record that you know that the base stops by itself, and why')
    s = verb(check, 'check everything; the entrance opens only if this passes')
    s.add_argument('--static', action='store_true', help='only what can be checked without the robot')
    def by_person(f, text, name):
        s = verb(f, text, name)
        s.add_argument('--who', default=os.environ.get('SUDO_USER', 'root'))
        if f is block:
            s.add_argument('--reason', default='')
    by_person(start, 'check, then open the entrance and let the AI move the robot', 'start')
    verb(stop, 'close the entrance')
    verb(status, 'show the state and check the logs')
    by_person(block, 'stop the AI and keep it stopped; people can still move the robot', 'block')
    by_person(resume, 'give the robot back to the AI', 'resume')
    by_person(block, 'old name of "block"', 'estop')
    by_person(resume, 'old name of "resume"', 'reset')
    verb(mcp, 'print the settings for an AI client')
    s = verb(run, 'run an AI program under its own account')
    s.add_argument('command', nargs=argparse.REMAINDER)
    args = p.parse_args()
    if getattr(args, 'command', None) and args.command[0] == '--':
        args.command.pop(0)
    if os.geteuid():
        sys.exit('ai-gate: run it with sudo')
    os.umask(0o022)
    os.environ.pop('AI_GATE_LOG_DIR', None)  # belongs to the service that runs this check
    try:
        args.f(args)
    except (Problem, subprocess.TimeoutExpired) as e:
        sys.exit(f'ai-gate: {e}')


if __name__ == '__main__':
    main()
