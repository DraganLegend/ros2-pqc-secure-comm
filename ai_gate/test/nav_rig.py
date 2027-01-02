"""The machine for nav_checks.py: a robot with the real Nav2 (nav_sim.py is its body), SROS2 switched on, the limiter in the mode "navigate",
the core, and the entrance, each as a systemd unit under its own account. install.sh has run before. Needs root.

"apply" and "check" do not know the mode "navigate" yet; what they will have to do is in install_core() and configure().
"""
import grp, importlib.util, json, math, os, pwd, re, select, shutil, signal, socket, subprocess, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OPT, ETC, UNITS, WORK = Path('/opt/ai-gate'), Path('/etc/ai-gate'), Path('/etc/systemd/system'), Path('/var/lib/nav-rig')
RUN = OPT / 'ros_run'
LIMITER, CORE, ENTRANCE, SIM, LOC, NAV = ('ai-gate-limiter.service', 'ai-gate-core.service', 'nav-entrance.service', 'robot-sim.service',
                                          'robot-localisation.service', 'robot-navigation.service')
AREA = [[0.3, 0.3], [15.7, 0.3], [15.7, 8.7], [0.3, 8.7]]
PLACES = {'desk': [2.5, 4.5, 0.0], 'printer': [12.5, 4.5, 0.0], 'door': [6.0, 2.2, 0.0], 'shelf': [9.0, 6.6, 3.14]}
BOXES = [(5.0, 6.2, 0.6, 0.6), (10.6, 2.4, 0.5, 0.9), (13.6, 6.9, 0.8, 0.4), (2.2, 7.4, 0.4, 0.8), (1.4, 1.4, 0.7, 0.3)]  # x, y, width, height


def sh(*a, timeout=120, check=False):
    r = subprocess.run([str(x) for x in a], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f'{a}: {r.stdout} {r.stderr}')
    return r


def until(what, seconds, step=0.05):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := what():
            return got
        time.sleep(step)
    return None


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def ask(path, m, seconds=5):
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(seconds)
        c.connect(str(path))
        c.sendall(json.dumps(m).encode() + b'\n')
        data = b''
        while part := c.recv(1 << 20):
            data += part
        return json.loads(data)


# ---------------------------------------------------------------- the world


def world(path, name='room', boxes=BOXES, cell=0.05, size=(16.0, 9.0)):
    w, h = (round(x / cell) for x in size)
    cells = bytearray(b'\xfe' * (w * h))

    def fill(x, y, dx, dy):
        for line in range(max(0, round(y / cell)), min(h, round((y + dy) / cell))):
            for col in range(max(0, round(x / cell)), min(w, round((x + dx) / cell))):
                cells[(h - 1 - line) * w + col] = 0
    for wall in ((0, 0, size[0], 0.15), (0, size[1] - 0.15, size[0], 0.15), (0, 0, 0.15, size[1]), (size[0] - 0.15, 0, 0.15, size[1]), *boxes):
        fill(*wall)
    (path / f'{name}.pgm').write_bytes(b'P5\n%d %d\n255\n' % (w, h) + cells)
    (path / f'{name}.yaml').write_text(f'image: {name}.pgm\nresolution: {cell}\norigin: [0.0, 0.0, 0.0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.25\nmode: trinary\n')


LOCALISATION = '''
import sys
from launch import LaunchDescription, LaunchService
from launch_ros.actions import Node
map_, params, *nodes = sys.argv[1:]
s = LaunchService(argv=[])
s.include_launch_description(LaunchDescription([
    Node(package='nav2_map_server', executable='map_server', name='map_server', parameters=[params, {'yaml_filename': map_}]),
    *([Node(package='nav2_amcl', executable='amcl', name='amcl', parameters=[params])] if 'amcl' in nodes else []),
    Node(package='nav2_lifecycle_manager', executable='lifecycle_manager', name='lifecycle_manager_localization',
         parameters=[{'autostart': True, 'node_names': nodes}])]))
sys.exit(s.run())
'''


def unit(name, start, account='robot', more=''):
    (UNITS / name).write_text(f'[Unit]\nDescription=test: {name}\nStartLimitIntervalSec=0\n\n[Service]\nUser={account}\nWorkingDirectory=/\nExecStart={start}\n'
                              f'Environment=AI_GATE_LOG_DIR=/tmp/ros-{account}\nKillMode=control-group\nTimeoutStopSec=5\n{more}\n[Install]\nWantedBy=multi-user.target\n')


def install_core(source=HERE.parent):
    """What the installation will have to do for the mode "navigate" (step 4). Once per machine."""
    gate = load(OPT / 'ai_gate.py')
    for f in ('nav_core.py', 'restart_navigation.py', 'limiter.py', 'ros_side.py'):
        shutil.copy(source / f, OPT / f)
    gate.ACCOUNT['core'] = gate.GROUP['core'] = 'aigate-core'
    c = gate.load()
    gate.ensure_accounts(c)
    core = load_core()
    plain, rights = gate.policies, core.rights(settings())
    gate.policies = lambda c: plain(c, rights)
    gate.make_keys(c)
    (UNITS / f'{LIMITER}.d').mkdir(exist_ok=True)
    shutil.copy(source / 'units/ai-gate-limiter-navigate.conf', UNITS / f'{LIMITER}.d/navigate.conf')
    for f in (source / 'units').iterdir():
        if f.suffix != '.conf':
            shutil.copy(f, UNITS / f.name)
    (ETC / 'navigation.env').write_text(f'UNIT={NAV}\n')
    limiter = json.loads((ETC / 'limiter.json').read_text())
    limiter.update(navigate=True, core={'socket': '/run/ai-gate-limiter/core.sock', 'uid': pwd.getpwnam('aigate-core').pw_uid, 'gid': grp.getgrnam('aigate-core').gr_gid,
                                        'hears': core.hears(settings())})
    (ETC / 'limiter.json').write_text(json.dumps(limiter))
    entrance = json.loads((ETC / 'rosbridge.yaml').read_text())
    entrance['rosbridge_websocket']['ros__parameters'].update(topics_pub_glob="['/agent/request']", topics_sub_glob="['/agent/status']")
    (ETC / 'rosbridge.yaml').write_text(json.dumps(entrance))
    bridge = (UNITS / 'ai-gate-bridge.service').read_text()
    start = re.search('^ExecStart=(.*)$', bridge, re.M)[1]
    unit(ENTRANCE, start, 'aigate-bridge', 'Environment=AI_GATE_CORE=/run/ai-gate-core/entrance.sock\nRestart=always\nRestartSec=1\n')


def load_core():
    """The module, for its settings and its map id. In a process with the system's Python and without ROS."""
    import sys
    sys.path.insert(0, str(OPT)) if str(OPT) not in sys.path else None
    import nav_core
    return nav_core


def settings(**change):
    """core.json. `change`: sections, merged into these."""
    c = {'limiter': '/run/ai-gate-limiter/core.sock', 'hears': ['/cmd_vel', '/cmd_vel_teleop'], 'state': '/var/lib/ai-gate-core', 'run': '/run/ai-gate-core',
         'entrance': pwd.getpwnam('aigate-bridge').pw_uid, 'restart': True,
         'topics': {'request': '/agent/request', 'status': '/agent/status', 'odom': '/odom', 'tf': '/tf', 'scan': '/scan', 'corrected': '/amcl_pose', 'map': '/map', 'estop': ''},
         'actions': {'goal': '/navigate_to_pose', 'parts': ['/follow_path', '/spin', '/backup', '/drive_on_heading'],
                     'others': ['/navigate_through_poses', '/follow_waypoints', '/dock_robot', '/undock_robot']},
         'ready': '/lifecycle_manager_navigation/is_active', 'frames': {'map': 'map', 'odom': 'odom'},
         'robot': {'speed': 0.3, 'turn': 0.8, 'brake': 0.5, 'driver_s': 0.5, 'radius': 0.22, 'turn_radius': 0.15},
         'localisation': {'source': 'amcl', 'error': 0.4, 'pose_age': 0.5},
         'map': {'id': '0' * 16, 'allowed': AREA, 'places': PLACES},
         'goal': {'seconds': 120.0, 'distance': 25.0},
         'budget': [{'window': 60.0, 'distance': 100000.0, 'seconds': 100000.0, 'actions': 1000}]}
    for k, v in change.items():
        c[k] = {**c[k], **v} if type(v) is dict else v
    return c


# ---------------------------------------------------------------- the programs


revived = []


def hung(seconds=12):
    """The ROS programs on this computer in which a thread of the communication library stands still that always has something to do: the
    clock, or "who is there". Such a program hears nobody new and does not come back; the core and the limiter look at themselves for that."""
    def look():
        now = {}
        for t in Path('/proc').glob('[0-9]*/task/[0-9]*'):
            try:
                name = (t / 'comm').read_text().strip()
                if name.startswith('dds.ev') or name == 'dds.udp.7400':
                    words = (t.parent.parent / 'cmdline').read_bytes().decode().split('\0')
                    who = ' '.join(os.path.basename(w) for w in words[:3] if w and not w.startswith('-'))
                    now[t] = who, name, [x for x in (t / 'status').read_text().splitlines() if 'ctxt_switches' in x]
            except OSError:
                pass
        return now
    before = look()
    time.sleep(seconds)
    after = look()
    return sorted({f'{who}: {name}' for t, (who, name, n) in after.items() if t in before and before[t][2] == n})


class Rig:
    def __init__(self, loc='amcl', start=PLACES['desk'], gate=True, sim=None, boxes=BOXES):
        """`loc`: "amcl", or "truth": the simulation says where it is. gate=False: the base listens to Nav2 directly, there is no core."""
        self.loc, self.gate = loc, gate
        self.sock, self.change, self.map = f'/run/robot-sim/{os.getpid()}.sock', {}, None
        self.proven, self.set, self.agent = False, {}, None
        for name in (ENTRANCE, CORE, NAV, 'robot-fake.service', LOC, SIM):
            sh('systemctl', 'stop', name)
        WORK.mkdir(exist_ok=True)
        WORK.chmod(0o755)
        world(WORK, boxes=boxes)
        world(WORK, 'other', [*boxes[1:], (7.0, 4.0, 0.3, 0.3)])
        (WORK / 'localisation.py').write_text(LOCALISATION)
        share = sh(RUN, 'open', 'ros2', 'pkg', 'prefix', 'nav2_bringup', check=True).stdout.strip() + '/share/nav2_bringup'
        params = Path(f'{share}/params/nav2_params.yaml').read_text().replace('use_external_detection_pose: true', 'use_external_detection_pose: false')
        (WORK / 'params.yaml').write_text(params)
        remap = '--ros-args -r /cmd_vel:=/base/cmd_vel' if gate else ''
        unit(SIM, f'{RUN} robot python3 {HERE}/nav_sim.py {self.sock} {start[0]} {start[1]} {start[2]} {"truth" if loc == "truth" else ""} {remap}', more='RuntimeDirectory=robot-sim\n')
        unit(LOC, f'{RUN} robot python3 {WORK}/localisation.py {WORK}/room.yaml {WORK}/params.yaml map_server {"amcl" if loc == "amcl" else ""}')
        unit(NAV, f'{RUN} robot ros2 launch nav2_bringup navigation_launch.py params_file:={WORK}/params.yaml use_composition:=False use_respawn:=True')
        sh('systemctl', 'daemon-reload', check=True)
        sh('systemctl', 'start', SIM, LOC, NAV, check=True)
        if gate:
            sh('systemctl', 'restart', LIMITER, check=True)
        self.person = Person()
        self.wait_for_robot(sim)

    def wait_for_robot(self, sim=None):
        if not until(lambda: Path(self.sock).exists() and self.sim('state')['map'], 60, 0.3):
            raise RuntimeError('the simulated robot does not start:\n' + self.journal(SIM, LOC))
        if sim:
            self.sim('set', **sim)
        self.localise()

    def sim(self, do, **m):
        self.set.update(m if do == 'set' else {})
        return ask(self.sock, {'do': do, **m})

    def localise(self):
        """A person says where the robot is, until the localisation has it and Nav2 is up."""
        def tell():
            if self.loc == 'amcl':
                self.person.ask('initialpose', at=self.sim('state')['pose'])
            return until(lambda: self.person.ask('up'), 3, 0.5)
        for _ in range(3):  # sometimes one of its nodes does not find the others at the start; the core has the same answer, see Core.restart()
            if until(tell, 60):
                return
            print('NOTE rig       Nav2 did not become active in 60 s and is started again', flush=True)
            sh('systemctl', 'restart', NAV)
        raise RuntimeError('Nav2 does not become active:\n' + self.journal(NAV, LOC)[-3000:])

    def configure(self, keep=False, **change):
        """New settings for the core, and a start from nothing. `keep`: its files stay, as after a crash."""
        self.change = change
        sh('systemctl', 'stop', CORE, 'ai-gate-restart-navigation.path')
        for name in () if keep else ('goals.json', 'position.json'):
            Path('/var/lib/ai-gate-core', name).unlink(missing_ok=True)
        c = settings(**change)
        if self.map:
            c['map']['id'] = self.map
        (ETC / 'core.json').write_text(json.dumps(c))
        sh('systemctl', 'daemon-reload')
        sh('systemctl', 'start', 'ai-gate-core.socket', CORE, 'ai-gate-restart-navigation.path', ENTRANCE, check=True)

    def open(self, probe=True, **change):
        """Configures, confirms the position like a person at the robot, and gives the robot to the AI. `probe`: see works()."""
        if not self.map:  # as in an installation: the first start says which map there is
            self.configure(**change)
            self.map = until(lambda: self.core().get('map'), 60, 0.3)
        self.configure(**change)
        if not self.hand_over():
            raise RuntimeError(f'the robot does not get ready: {self.core()}\n' + self.journal(CORE, LIMITER)[-3000:])
        if probe and not self.proven:
            self.works()
            self.proven = True
            self.hand_over()

    def revive(self):
        """Did one of the robot's own programs hang (see hung)? Then the robot stands and nothing brings it back; that is not the gate's doing, and
        happens without it as well. All of the robot's programs start again. The core and the limiter have to notice it themselves."""
        found = hung()
        if any('nav_core' in f or 'limiter' in f for f in found):
            raise RuntimeError(f'a program of the gate hangs and has not noticed it: {found}')
        if not found:
            return False
        revived.append(found)
        print('NOTE rig       programs of the robot hang in the communication library and are started again:', found, flush=True)
        self.person.p.kill()
        settings = dict(self.set)
        sh('systemctl', 'restart', SIM, LOC, NAV, *([ENTRANCE] if self.gate else []), check=True)
        self.person = Person()
        self.wait_for_robot(settings)
        if self.agent:
            self.agent.open()
        return True

    def works(self):
        """A person drives a little way and back, before anything is measured. Now and then a node of Nav2 starts without hearing one of the
        others, with or without the gate, and never moves the robot. Then Nav2 is started again. But if the limiter is the one that does not
        hear, that is an error."""
        for _ in range(3):
            x, y, yaw = self.sim('state')['pose']
            t0, ahead = time.monotonic(), [x + (1.0 if x < 7.5 else -1.0), y, yaw]
            goal = until(lambda: self.person.ask('go', to=ahead), 20, 0.5)
            if goal and until(lambda: self.way(t0) > 0.5, 20, 0.2):
                self.arrives_or_not(goal)
                self.arrives_or_not(self.person.ask('go', to=[x, y, yaw]))
                self.still()
                return
            if self.revive():
                continue
            heard = self.limiter()['heard']['navigation'] if self.gate else 0
            self.person.ask('go', to=ahead)
            time.sleep(6)  # the limiter may need 5 s (SWITCH_S) until it knows that these speeds are for the goal of a person
            state = self.core() if self.gate else ''
            speeds = self.tap()
            heard = self.limiter()['heard']['navigation'] - heard if self.gate else None
            print('NOTE rig       Nav2 does not move the robot after the start; it is started again.', speeds, 'heard by the limiter:', heard, state,
                  '\n' + self.journal(NAV, lines=12)[-1500:], flush=True)
            if self.gate and speeds['/cmd_vel'][1] and not speeds['/base/cmd_vel'][1]:
                raise RuntimeError('the limiter does not let the goal of a person through')
            sh('systemctl', 'restart', NAV)
            self.localise()
            if self.gate:
                self.hand_over()
        raise RuntimeError('Nav2 does not move the robot after three starts')

    def arrives_or_not(self, goal):
        if goal:
            self.person.arrives(goal, 40)

    def tap(self):
        p = pwd.getpwnam('robot')
        r = subprocess.run(['setpriv', f'--reuid={p.pw_uid}', f'--regid={p.pw_gid}', '--init-groups', '--', 'env', 'AI_GATE_LOG_DIR=/tmp', str(RUN), 'robot', 'python3',
                            str(HERE / 'nav_tap.py')], capture_output=True, text=True, cwd='/', timeout=60)
        return json.loads(r.stdout.splitlines()[-1])

    def hand_over(self, seconds=60):
        def ok():
            s = self.core()
            if s.get('lock') and s.get('seen_position'):
                self.core('position-ok', pose=s['seen_position'])
            if s.get('person_has_control') is not False:
                ask('/run/ai-gate/control.sock', {'do': 'resume'})
            return s.get('ready')
        return until(ok, seconds, 0.2) or self.revive() and until(ok, seconds, 0.2)

    def core(self, do='status', **m):
        try:
            return ask('/run/ai-gate/core.sock', {'do': do, **m}, 3)
        except (OSError, ValueError):
            return {}

    def limiter(self, do='status', **m):
        return ask('/run/ai-gate/control.sock', {'do': do, **m})

    def journal(self, *units, lines=60):
        return sh('journalctl', '--no-pager', '-o', 'cat', '-n', lines, *(x for u in units for x in ('-u', u))).stdout

    def pid(self, name):
        return int(sh('systemctl', 'show', '-P', 'MainPID', name).stdout or 0)

    def restarts(self, name):
        return int(sh('systemctl', 'show', '-P', 'NRestarts', name).stdout or 0)

    def pids(self, program, word=''):
        """The processes of Nav2 with this name, and this word in the command line."""
        found = []
        for p in Path('/proc').iterdir():
            try:
                line = (p / 'cmdline').read_bytes().decode()
                if p.name.isdigit() and os.path.basename(line.split('\0')[0]) == program and word in line:
                    found.append(int(p.name))
            except OSError:
                pass
        return found

    # what the base got, and what the robot did

    def zero_after(self, t0, seconds):
        """Seconds from t0 until the base got its last speed and from then on only zeros, up to `seconds`. -1: it did not drive at t0. None: it did not stop."""
        time.sleep(max(0, t0 + seconds - time.monotonic()))
        log = self.sim('commands', since=t0 - 1)
        before, after = [c for c in log if c[0] <= t0], [c for c in log if t0 < c[0] <= t0 + seconds]
        if not before or not any(before[-1][1:]):
            return -1.0
        if not after or any(after[-1][1:]):
            return None
        last = max((i for i, c in enumerate(after) if any(c[1:])), default=-1)
        return round(after[last + 1][0] - t0, 3)

    def way(self, t0, t1=math.inf):
        """Metres that the robot really drove between two times. When somebody moves it by hand, that does not count."""
        p = [x for x in self.sim('track', since=t0) if x[0] <= t1]
        return p[-1][5] - p[0][5] if p else 0.0

    def drives(self, seconds=20, speed=0.15):
        """Waits until the robot is on its way."""
        return until(lambda: abs(self.sim('state')['v']) > speed, seconds)

    def still(self, seconds=5):
        return until(lambda: abs(self.sim('state')['v']) < 0.001 and abs(self.sim('state')['w']) < 0.001, seconds)


class Person:
    """nav_person.py, with the identity of the robot's own nodes."""

    def __init__(self):
        p = pwd.getpwnam('robot')
        self.p = subprocess.Popen(['setpriv', f'--reuid={p.pw_uid}', f'--regid={p.pw_gid}', '--init-groups', '--', str(RUN), 'robot', 'env', 'AI_GATE_LOG_DIR=/tmp',
                                   'python3', '-u', str(HERE / 'nav_person.py')], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open('/tmp/person.log', 'w'), text=True, bufsize=1, cwd='/')
        if not select.select([self.p.stdout], [], [], 60)[0] or self.p.stdout.readline() != 'ready\n':
            raise RuntimeError('nav_person.py does not start: ' + Path('/tmp/person.log').read_text()[-2000:])

    def ask(self, do, **m):
        self.p.stdin.write(json.dumps({'do': do, **m}) + '\n')
        return json.loads(self.p.stdout.readline())

    def arrives(self, goal, seconds=90):
        return until(lambda: self.ask('result', id=goal), seconds, 0.2)


class Agent:
    """The AI: a websocket client of the real entrance."""

    def __init__(self, port=9090):
        import websocket
        self.statuses, self.count, self.port, self.module = [], 0, port, websocket
        self.open()

    def open(self):
        before = len(self.statuses)
        self.ws = until(self.connect, 40, 0.5)
        if not self.ws:
            raise RuntimeError('the entrance does not answer')
        self.send({'op': 'advertise', 'topic': '/agent/request', 'type': 'std_msgs/msg/String'})
        self.send({'op': 'subscribe', 'topic': '/agent/status', 'type': 'std_msgs/msg/String'})
        threading.Thread(target=self.listen, daemon=True).start()
        if not until(lambda: len(self.statuses) > before, 20):
            raise RuntimeError('no /agent/status')
        time.sleep(1)  # until the core has found the new publisher

    def connect(self):
        try:
            return self.module.create_connection(f'ws://127.0.0.1:{self.port}', timeout=10)
        except OSError:
            return None

    def send(self, m):
        self.ws.send(json.dumps(m))

    def listen(self):
        self.ws.settimeout(None)
        try:
            while m := self.ws.recv():
                m = json.loads(m)
                if m.get('op') == 'publish':
                    self.statuses.append((time.monotonic(), json.loads(m['msg']['data'])))
        except Exception:  # noqa: BLE001 (closed)
            pass

    def raw(self, text):
        self.send({'op': 'publish', 'topic': '/agent/request', 'msg': {'data': text}})

    def go(self, to):
        self.count += 1
        name = f'{os.getpid()}-{id(self)}-{self.count}'
        self.raw(json.dumps({'do': 'navigate', 'id': name, 'to': to}))
        return name

    def stop(self):
        self.raw('{"do": "stop"}')

    def status(self):
        return self.statuses[-1][1]

    def goal(self, name):
        """The newest that the core has said about this request: its state, "refused", or None."""
        for _, s in reversed(self.statuses[-400:] if name else []):
            if (s['goal'] or {}).get('id') == name:
                return s['goal']
            if (s['refused'] or {}).get('id') == name:
                return {'state': 'refused', 'why': s['refused']['why']}

    def ends(self, name, seconds=90):
        return until(lambda: (g := self.goal(name)) and g['state'] != 'going' and g, seconds)


def robot_account():
    if sh('id', 'robot').returncode:
        sh('useradd', '--create-home', '--groups', 'aigate-robot', 'robot', check=True)
