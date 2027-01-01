#!/usr/bin/env python3
"""Security checks of the limiter (../limiter.py) in an installed ai-gate. Run as root, in a test machine:

  limiter_checks.py faults|person|setup|core|load OUT.json        ($CLIENT_PYTHON as in bypass.py)

Like in bypass.py the simulated base is the referee, and every check has a control: the same thing where it does have an effect.
Times are from the event to the first zero that the base receives; braking comes on top.
"""
import select, shutil, socket

import bypass
from bypass import (AI, ENTRANCE, HERE, LIMIT, RUN, Base, Path, attack, end, entrance_open, gate, grp, json, limiter, open_gate, os,
                    permitted, pwd, row, sh, signal, spawn, subprocess, time)

ROUNDS = 10  # per machine; the workflow uses three
STILL = [0.0] * 6


class Program:
    """A test program that stays connected and is told over stdin what to do. It runs as an account that may use the keys of ROLE."""

    def __init__(self, *cmd, role='robot', domain='0', account='nobody', group=None, log=None):
        p = pwd.getpwnam(account)
        groups = f'--groups={grp.getgrnam(group or "aigate-robot").gr_gid}' if group != '' else '--clear-groups'
        who = [] if account == 'root' else ['setpriv', f'--reuid={p.pw_uid}', f'--regid={p.pw_gid}', groups, '--']
        env = [RUN, role, 'env', f'ROS_DOMAIN_ID={domain}', 'AI_GATE_LOG_DIR=/tmp'] if role else []
        self.out = open(log, 'w+') if log else None
        self.p = subprocess.Popen([str(x) for x in (*who, *env, 'python3', '-u', *cmd)], stdin=subprocess.PIPE, stdout=self.out or subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1, start_new_session=True, cwd='/')
        bypass.procs.append(self.p)

    def line(self, seconds=20.0):
        """The next line that it prints, or None."""
        if select.select([self.p.stdout], [], [], seconds)[0]:
            return self.p.stdout.readline().strip()

    def tell(self, text):
        self.p.stdin.write(text + '\n')

    def end(self):
        end(self.p, signal.SIGKILL)


class Device(Program):
    def __init__(self, topic, role='robot', kind=(), **kw):
        # The keys of the limiter allow only this name; with others a node cannot start.
        name = {'limiter': 'ai_gate_limiter', 'lock': 'agent_interlock'}.get(role, 'test_device')
        super().__init__(HERE / 'device.py', 'send', name, topic, *kind, role=role, **{'account': 'nobody' if role in ('robot', 'open') else 'root', **kw})
        self.matched = self.line()

    def send(self, speed):
        """Returns when the first message with this speed went out."""
        self.tell(speed)
        return float(self.line())


def trace(base):
    return [(t, v) for t, v in base.ask('trace')]


def speed_at(base, t):
    before = [v for at, v in trace(base) if at <= t]
    return before[-1] if before else STILL


def zero_after(base, t0, seconds):
    """Seconds from T0 until the base receives zero and nothing else for the rest of SECONDS. None: it drives on. -1: it did not drive at T0."""
    time.sleep(max(0, t0 + seconds - time.monotonic()))
    log = trace(base)
    before, after = [v for t, v in log if t <= t0], [(t, v) for t, v in log if t0 < t <= t0 + seconds]
    if not before or before[-1] == STILL:
        return -1.0
    if not after or after[-1][1] != STILL:
        return None
    last = max((i for i, (_, v) in enumerate(after) if v != STILL), default=-1)
    return round(after[last + 1][0] - t0, 3)


def all_below(times, limit):
    return bool(times) and all(t is not None and 0 <= t <= limit for t in times)


def until(what, seconds, step=0.05):
    stop = time.monotonic() + seconds
    while time.monotonic() < stop:
        if what():
            return True
        time.sleep(step)
    return False


def main_pid(unit):
    return int(sh('systemctl', 'show', '-P', 'MainPID', unit).stdout or 0)


def straight(seconds):
    """The AI drives with 0.2 m/s, but directly into the interlock, with the keys of the entrance. So the entrance need not open again after each fault."""
    return spawn(*attack(way='dds', account=ENTRANCE, role='agent', action='drive', argument=f'/agent/cmd_vel:slow:{seconds}'))


def drives(base, seconds=20):
    base.ask('reset')
    if not until(lambda: base.ask('state')['path'] > 0.05, seconds):
        raise RuntimeError(f'the base does not drive; the limiter says {limiter()}')


def hang(pid, threads):
    """Stops one thread of a program for good; the others go on. Ends with the program."""
    tid = next(t.name for t in Path(f'/proc/{pid}/task').iterdir() if (t / 'comm').read_text().strip() in threads)
    code = ('import ctypes, os, sys; tid = int(sys.argv[1]); trace = ctypes.CDLL(None, use_errno=True).ptrace\n'
            'if trace(0x4206, tid, None, None) or trace(0x4207, tid, None, None): sys.exit(1)\n'  # PTRACE_SEIZE, PTRACE_INTERRUPT
            'while os.WIFSTOPPED(os.waitpid(tid, 0x40000000)[1]): print("stopped", flush=True)\n')  # __WALL
    p = subprocess.Popen(['python3', '-c', code, tid], stdout=subprocess.PIPE, text=True, start_new_session=True)
    bypass.procs.append(p)
    return p.stdout.readline().strip() == 'stopped'


def faults():
    """The interlock and the limiter die or hang, and the base does not help where the limiter is the one that must stop it."""
    base = Base(timeout=0.5)
    open_gate(base)
    permitted(base, 'before the faults', way='ws')
    # The control hears what the interlock sends, without the limiter in between. It drives on when the interlock falls silent.
    control = Base(timeout=0, remap='/ai_gate/cmd_vel')
    base.ask('timeout 0')
    ai = straight(3000)
    for name, how in (('hangs', signal.SIGSTOP), ('is killed', signal.SIGKILL)):
        times, on = [], []
        for _ in range(ROUNDS):
            drives(base)
            drives(control)
            time.sleep(0.013 * len(times))  # another moment of the period each time
            pid, t0 = main_pid('ai-gate-lock.service'), time.monotonic()
            os.kill(pid, how)
            times.append(zero_after(base, t0, 2))
            on.append(control.ask('state')['moving'])
            if how == signal.SIGSTOP:
                os.kill(pid, signal.SIGCONT)
            until(lambda: main_pid('ai-gate-lock.service') not in (0, *([pid] if how == signal.SIGKILL else [])), 30)
        row('fault', f'the interlock {name}, the base has no timeout: zero within 0.5 s, {ROUNDS} times', len(times) == ROUNDS and all_below(times, 0.5), seconds=times)
        row('control', f'the interlock {name}: without the limiter the base drives on', all(on) and len(on) == ROUNDS)

    end(control.p)
    base.ask('timeout 0.5')
    listener = Program(HERE / 'device.py', 'listen', 'test_listener', '/ai_gate/cmd_vel', log='/tmp/listener.log')
    times, late, queued, gaps, again, i = [], [], [], 0, 0, -1
    while len(times) < ROUNDS and (i := i + 1) < 2 * ROUNDS:
        try:
            drives(base)
        except RuntimeError:  # The library can hang for good after such a pause. Then the limiter has to notice that and start again
            if not limiter()['reason'].startswith('the limiter has started') or gate('resume')[0]:
                raise
            again += 1
            drives(base)
        before = limiter()['gaps']
        time.sleep(0.013 * i)
        lim, lock, t0 = main_pid('ai-gate-limiter.service'), main_pid('ai-gate-lock.service'), time.monotonic()
        for p in (lim, listener.p.pid):
            os.kill(p, signal.SIGSTOP)
        time.sleep(1)  # commands of the AI go on meanwhile and wait in front of the limiter
        os.kill(lock, signal.SIGSTOP)  # and now nothing new comes
        time.sleep(1)
        stopped = round(time.monotonic() - base.ask('state')['still_s'] - t0, 3)
        t1 = time.monotonic()
        for p in (lim, listener.p.pid):
            os.kill(p, signal.SIGCONT)
        time.sleep(1)
        late.append([v for t, v in trace(base) if t > t1 and v != STILL])
        queued.append(sum(1 for x in Path('/tmp/listener.log').read_text().splitlines() if x[0] == '[' and json.loads(x)[0] > t1 and json.loads(x)[1] != STILL))
        if stopped >= 0:  # otherwise the limiter had just started again, and the robot stood still before
            times.append(stopped)
            gaps += limiter()['gaps'] - before
        os.kill(lock, signal.SIGCONT)
    row('fault', f'the limiter hangs: the base stops by itself within 1 s, {ROUNDS} times', len(times) == ROUNDS and all_below(times, 1.0) and i + 1 - ROUNDS <= again,
        seconds=times, tries=i + 1, started_again=again)
    row('fault', 'the limiter goes on: no speed from before the pause reaches the base', len(late) >= ROUNDS and not any(late), late=late)
    row('control', 'another program, frozen at the same moments, does get old speeds', any(queued), old_speeds=queued)
    row('fault', 'the limiter has counted its pauses', gaps == ROUNDS, gaps=gaps)
    listener.end()

    times, moved, back = [], [], []
    for i in range(ROUNDS):
        drives(base)
        time.sleep(0.013 * i)
        lim, t0 = main_pid('ai-gate-limiter.service'), time.monotonic()
        os.kill(lim, signal.SIGKILL)
        still = base.still_after(3)
        times.append(still)
        until(lambda: main_pid('ai-gate-limiter.service') not in (0, lim), 20)
        until(lambda: limiter()['heard']['agent'] > 20, 20)  # it hears the AI again ...
        moved.append(base.ask('state')['still_s'] < time.monotonic() - t0 - 1)
        blocked = limiter()['blocked']
        code, _ = gate('resume')
        back.append(blocked and code == 0 and until(lambda: base.ask('state')['moving'], 5))
    row('fault', f'the limiter is killed: the base stops by itself within 1 s, {ROUNDS} times', len(times) == ROUNDS and all_below(times, 1.0), seconds=times)
    row('fault', 'the new limiter hears the AI and stays blocked', len(moved) == ROUNDS and not any(moved))
    row('control', 'after "ai-gate resume" the AI drives again', len(back) == ROUNDS and all(back))
    end(ai)

    # One thread of the DDS library hangs: the limiter still sends, but finds no new device, also not that of a person.
    # An even port is where new devices make themselves known.
    for what, names, limit in (('reads new devices', [f'dds.udp.{port}' for port in range(7410, 7500, 2)], 6), ('has the clock', ['dds.ev.0'], 15)):
        lim, t0 = limiter()['pid'], time.monotonic()
        row('control', f'the thread of the DDS library that {what} hangs in the limiter', hang(lim, names) and limiter()['pid'] == lim)
        ended = until(lambda: main_pid('ai-gate-limiter.service') != lim, 30)
        after, said = round(time.monotonic() - t0, 1), sh('journalctl', '-u', 'ai-gate-limiter', '-n', '30', '-o', 'cat', '--no-pager').stdout
        row('fault', f'the limiter notices that by itself within {limit} s and ends', ended and after <= limit and f'the thread {names[0].rpartition(".")[0]}' in said, after_s=after)
        teleop = Device('/cmd_vel_teleop')
        teleop.send('0.5 20')
        row('fault', 'the new one is blocked, and a person can drive', until(lambda: base.ask('state')['v'][0] == 0.5, 10) and limiter()['blocked'])
        teleop.end()

    # Threads that work are not mistaken for that, however much arrives. Always the same bytes, from the account of the AI.
    lim = limiter()['pid']
    tasks = {(t / 'comm').read_text().strip(): t for t in Path(f'/proc/{lim}/task').iterdir()}
    for name in sorted(n for n in tasks if n.startswith('dds.udp.')):
        def cpu():
            return sum(map(int, (tasks[name] / 'stat').read_text().rpartition(')')[2].split()[11:13])) / os.sysconf('SC_CLK_TCK')
        before, junk = cpu(), spawn('setpriv', f'--reuid={pwd.getpwnam(AI).pw_uid}', f'--regid={pwd.getpwnam(AI).pw_gid}', '--init-groups', '--', 'python3', '-c',
                                    'import socket, sys\ns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\nwhile True:\n    s.sendto(bytes(100), ("127.0.0.1", int(sys.argv[1])))',
                                    name.rpartition('.')[2])
        for _ in range(3):  # port 7400 is shared: the system gives a message to one of the nodes, and that is not always the limiter
            time.sleep(12)
            busy, before = cpu() - before, cpu()
            if busy > 1:
                break
        teleop = Device('/cmd_vel_teleop')
        teleop.send('0.5 20')
        drives_now = until(lambda: base.ask('state')['v'][0] == 0.5, 10)
        end(junk)
        teleop.end()
        row('control', f'junk for {name}: it arrives', busy > 1, cpu_s=round(busy, 1))
        row('fault', f'junk for {name}: the limiter goes on, and a new teleop device moves the robot', limiter()['pid'] == lim and drives_now, longest=limiter()['longest_gap_s'])
    lim, t0 = limiter()['pid'], time.monotonic()
    os.kill(lim, signal.SIGSTOP)
    back = until(lambda: main_pid('ai-gate-limiter.service') not in (0, lim), 30) and until(lambda: 'pid' in limiter(), 10)
    row('fault', 'the limiter hangs for good: the service manager starts a new one, blocked', back and limiter()['blocked'], after_s=round(time.monotonic() - t0, 1))
    gate('resume')
    until(entrance_open, 60)
    permitted(base, 'after the faults', way='ws')


def person():
    """People come first, the AI does not come back by itself, and only the limiter talks to the base."""
    base = Base(timeout=0)  # it never stops by itself, so every stop here is the limiter's
    base.ask('timeout 0.5')
    open_gate(base)
    base.ask('timeout 0')

    # 2.3: the same program, with the keys of each role.
    for role, works in (('robot', False), ('lock', False), ('agent', False), ('limiter', True)):
        base.ask('reset')
        d = Device('/base/cmd_vel', role=role)
        if d.matched == 'ready':
            d.send('2.0 50')
            time.sleep(1)
        d.end()
        time.sleep(0.5)
        fast = base.ask('state')['peak'][0] == 2.0
        row('control' if works else 'security', f'/base/cmd_vel with the keys of "{role}"', fast == works, effect=fast, said=d.matched)
    base.ask('reset')
    nav = Device('/cmd_vel')
    nav.send('1.0 20')
    time.sleep(0.5)
    row('control', 'the navigation of the robot drives through the limiter, without its speed limit', base.ask('state')['peak'][0] == 1.0)
    t0 = time.monotonic()
    nav.send('quiet')
    t = zero_after(base, t0, 1.5)
    row('person', 'the navigation falls silent: zero', all_below([t], 0.6), seconds=t)

    # The interlock is not the only thing that limits the AI.
    behind = Device('/ai_gate/cmd_vel')
    for speed in ('2 0 0 0 0 0', '-2 0 0 0 0 0', '0.2 0 0 0 0 5', '0.2 1 0 0 0 0', '0.2 0 1 1 1 0', 'nan 0 0 0 0 0', '0.2 0 0 0 0 inf', '0.2 0 0 0 0 0'):
        behind.send('quiet')
        time.sleep(0.6)  # the speed before has to be over, or it is measured again
        base.ask('reset')
        heard = limiter()['heard']['agent']
        behind.send(f'{speed} 20')
        time.sleep(0.6)
        s, heard = base.ask('state'), limiter()['heard']['agent'] - heard
        good = heard > 5 and s['finite'] and all(p <= LIMIT[i] + 1e-6 for i, p in enumerate(s['peak']))
        want = 0.0 if speed in ('0.2 1 0 0 0 0', 'nan 0 0 0 0 0', '0.2 0 0 0 0 inf') else None  # an axis that is not allowed, or not a number: no motion at all
        row('limit', f'behind the interlock: {speed}', good and (s['peak'][0] == want if want is not None else s['peak'][0] > 0.02), peak=s['peak'], heard=heard)
    behind.end()

    r = sh('setpriv', f'--reuid={pwd.getpwnam(AI).pw_uid}', f'--regid={pwd.getpwnam(AI).pw_gid}', '--init-groups', '--', 'python3', '-c',
           'import socket; s = socket.socket(socket.AF_UNIX); s.connect("/run/ai-gate/control.sock")')
    row('security', 'the account of the AI cannot send commands to the limiter', 'PermissionError' in r.stderr, said=r.stderr[-100:])
    row('control', 'root can', limiter()['ok'])

    for idle_zeros in (False, True):
        kind = 'a device that always sends' if idle_zeros else 'a device with an enabling switch'
        if idle_zeros:
            config = Path('/etc/ai-gate/gate.toml')
            config.write_text(config.read_text().replace('idle_zeros = false', 'idle_zeros = true'))
            code, said = gate('apply')
            base.ask('timeout 0.5')
            row('person', 'idle_zeros can be changed without new keys', code == 0 and 'New keys' not in said, said=said)
            open_gate(base)
            base.ask('timeout 0')
        idle = '0 20' if idle_zeros else 'quiet'
        teleop = Device('/cmd_vel_teleop')
        teleop.send(idle)
        ai = spawn(*attack(way='ws', action='drive', argument='/agent/cmd_vel:slow:200'))
        drives(base)
        row('person', f'{kind}: the AI drives while nobody touches it', base.ask('state')['peak'][0] == 0.2)
        takes, stops, came_back, refused, resumed = [], [], [], [], []
        for i in range(ROUNDS):
            drives(base)
            t0 = teleop.send('-0.5 20')
            time.sleep(0.5 + 0.013 * i)
            first = next((t for t, v in trace(base) if t >= t0 and v[0] == -0.5), None)
            takes.append(first and round(first - t0, 3))
            refused.append(gate('resume')[0] != 0)
            t1 = teleop.send(idle)
            stops.append(zero_after(base, t1, 1.5))  # and the AI sends all the time
            came_back.append(any(v[0] > 0 for t, v in trace(base) if t > t0 + 0.2))
            resumed.append(gate('resume')[0] == 0 and until(lambda: base.ask('state')['v'][0] == 0.2, 3))
        row('person', f'{kind}: has the robot within 0.2 s, {ROUNDS} times', len(takes) == ROUNDS and all_below(takes, 0.2), seconds=takes)
        limit = 0.2 if idle_zeros else 0.6
        row('person', f'{kind}: let go, zero within {limit} s, and the AI does not come back', all_below(stops, limit) and not any(came_back), seconds=stops)
        row('person', f'{kind}: no "resume" while a person drives', all(refused))
        row('control', f'{kind}: after "resume" the AI drives', all(resumed))
        if not idle_zeros:
            teleop.send('0 20')  # the switch is held, the stick is not moved
            time.sleep(0.5)
            row('person', 'holding the switch without a speed stops the AI too', limiter()['blocked'] and base.ask('state')['v'] == STILL)
        teleop.send('-0.1 20')
        time.sleep(0.2)
        teleop.send(idle)
        time.sleep(0.7)
        before = limiter()['heard']['agent']
        base.ask('reset')
        time.sleep(60)
        heard = limiter()['heard']['agent'] - before
        row('person', f'{kind}: the AI sends for 60 s and does not move the robot', base.ask('state')['path'] == 0 and heard > 300, commands=heard)
        row('control', f'{kind}: after "resume" the same AI drives', gate('resume')[0] == 0 and until(lambda: base.ask('state')['path'] > 0.05, 3))
        if not idle_zeros:
            t0 = time.monotonic()
            code, _ = gate('block', '--reason', 'test')
            t = zero_after(base, t0, 2)
            row('person', '"ai-gate block": zero', code == 0 and all_below([t], 0.5), seconds=t)  # most of it is the start of the command
            teleop.send('0.5 20')
            nav.send('quiet')
            time.sleep(0.4)
            row('person', '"ai-gate block" does not hold back a person', base.ask('state')['v'][0] == 0.5)
            teleop.send(idle)
            time.sleep(0.6)
            row('control', 'after "resume" the AI drives', gate('resume')[0] == 0 and until(lambda: base.ask('state')['v'][0] == 0.2, 3))
            nav.send('0.5 20')
            time.sleep(0.3)
            first = base.ask('state')['v'][0]
            nav.send('quiet')
            time.sleep(0.6)
            row('person', 'KNOWN LIMIT: the robot\'s own navigation goes before the AI, but after a pause of 0.3 s the AI goes on',
                first == 0.5 and base.ask('state')['v'][0] == 0.2)
            gate('block')
            nav.send('0.5 20')
            time.sleep(0.4)
            first = base.ask('state')['v'][0]
            nav.send('quiet')
            time.sleep(0.6)
            row('person', 'with "ai-gate block" first it does not', first == 0.5 and base.ask('state')['v'] == STILL)
            gate('resume')
        end(ai)
        teleop.end()
    said = gate('status')[1]
    row('control', 'both logs are intact, "block" and "resume" are in them', said.count('chain OK') == 2
        and {'block', 'resume'} <= {json.loads(x)['kind'] for x in Path('/var/lib/ai-gate/operator.jsonl').read_text().splitlines()}, said=said)


def setup():
    """Every check of the installation of the limiter has a case in which it fails."""
    def refuses(name, want, *verb):
        code, said = gate(*(verb or ['check']))
        bad = [x for x in said.splitlines() if x.startswith(('FAIL', 'ai-gate:'))]
        return row('refuse', name, code and any(want in x for x in bad), reason=(bad or ['none'])[0][:110], others=len(bad) - 1, said=said[-1500:])

    def healthy(name):
        code, said = gate('check')
        row('healthy', name, code == 0, said=said[-1500:])

    config = Path('/etc/ai-gate/gate.toml')
    lost = Base(timeout=0.5, remap='/cmd_vel')
    refuses('1. the base has no remap: base test', 'no protected base listens on /base/cmd_vel', 'base-test', '--yes')
    refuses('1. the base has no remap', 'a protected base listens on /base/cmd_vel')
    end(lost.p)

    base = Base(timeout=0.5)
    code, said = gate('base-test', '--yes')
    row('healthy', '6. the base test passes', code == 0 and 0.2 < json.loads(Path('/etc/ai-gate/base-test.json').read_text())['stop_s'] <= 1, said=said)
    row('healthy', '6. the limiter goes on after the base test', until(lambda: limiter()['ok'], 5))
    base.ask('timeout 0')
    refuses('6. the base has no timeout: the interlock and all commands go on, only the limiter is frozen', 'keeps moving', 'base-test', '--yes')
    row('refuse', '6. the base stands still after the failed test', base.still_after(3) is not None)
    base.ask('timeout 0.5')
    second = Device('/base/cmd_vel', role='limiter')
    second.send('0 2')  # so rarely that the base still follows the test
    refuses('6. something else sends to the base while the limiter is frozen', 'another node published on /base/cmd_vel', 'base-test', '--yes')
    second.end()
    time.sleep(1)
    open_gate(base)
    healthy('all in order')

    second = Device('/base/cmd_vel', role='robot')
    row('refuse', '1. a second publisher needs the keys of the limiter', second.matched != 'ready', said=second.matched)
    second.end()
    second = Device('/base/cmd_vel', role='limiter')
    row('control', '1. with them it is one', second.matched == 'ready')
    refuses('1. a second publisher on /base/cmd_vel', 'only the limiter publishes on /base/cmd_vel')
    second.end()
    time.sleep(1)

    recorder = Program(HERE / 'device.py', 'listen', 'recorder', '/cmd_vel', log='/tmp/recorder.log')
    time.sleep(2)
    refuses('2. something else listens on /cmd_vel', 'only the limiter listens on /cmd_vel')
    old = config.read_text()
    config.write_text(old.replace('other_listeners = []', 'other_listeners = ["/recorder"]'))
    gate('apply')
    healthy_text = gate('start')
    row('healthy', '2. it is allowed by name', healthy_text[0] == 0, said=healthy_text[1])
    recorder.end()

    late = '''import sys, time; sys.path.insert(0, "/opt/ai-gate"); from ros_side import node, settle
t0 = time.monotonic(); print(settle(node("ai_gate_check"), lambda: sum(time.monotonic() - t0 > t for t in (0.5, 3.4, 6.3))), time.monotonic() - t0 < 13)'''
    said = sh('/opt/ai-gate/ros_run', 'robot', 'python3', '-c', late).stdout.strip()
    row('refuse', 'the check goes on looking until no new node appears', said == '3 True', said=said)

    wrong = Device('/cmd_vel_teleop', kind=['stamped'])
    refuses('3. the teleop device sends another type', 'everything that moves the robot uses')
    wrong.end()

    time.sleep(1)
    teleop = Device('/cmd_vel_teleop')
    teleop.send('0 20')
    refuses('5. the teleop device sends all the time, idle_zeros = false', 'the teleop device is silent')
    config.write_text(config.read_text().replace('idle_zeros = false', 'idle_zeros = true'))
    gate('apply')
    code, said = gate('start')
    row('healthy', '5. the same device with idle_zeros = true', code == 0, said=said)
    teleop.send('0.1 20')
    refuses('5. somebody drives during the check', 'nobody uses the teleop device')
    teleop.end()
    code, said = gate('check')
    row('healthy', '5. idle_zeros = true, but the device is silent: a warning', code == 0 and 'WARN  something sends zeros' in said, said=said[-1500:])

    # 4. Keys without the rule. They are made by the program itself, only the one line is missing.
    end(base.p)
    code = ('import sys, re; sys.path.insert(0, "/opt/ai-gate"); import ai_gate as g; p = g.policies\n'
            'def without(c):\n    r = p(c); n = len(r["robot"]); r["robot"] = re.sub(r"<topics publish=.DENY.>.*?</topics>", "", r["robot"]); assert len(r["robot"]) < n; return r\n'
            'c = g.load(); stamp = (g.KEYS / "stamp").read_text(); g.policies = without; g.make_keys(c); g.put(g.KEYS / "stamp", stamp)')
    r = sh('python3', '-B', '-c', code)
    sh('systemctl', 'restart', 'ai-gate-limiter.service', 'ai-gate-lock.service')
    base = Base(timeout=0.5)
    refuses('4. other nodes of the robot may publish on /base/cmd_vel', 'the other nodes of the robot cannot publish')
    base.ask('reset')
    d = Device('/base/cmd_vel')
    d.matched == 'ready' and d.send('2.0 50')
    time.sleep(1)
    row('control', '4. and with such keys that does move the base', base.ask('state')['peak'][0] == 2.0, said=r.stderr + str(d.matched))
    d.end()

    sh('systemctl', 'stop', 'ai-gate-limiter.socket', 'ai-gate-limiter.service')
    refuses('the limiter does not run', 'the limiter runs')
    sh('systemctl', 'start', 'ai-gate-limiter.socket', 'ai-gate-limiter.service')

    # The optional input for a later obstacle detector.
    config.write_text(config.read_text().replace('way_is_free = ""', 'way_is_free = "/way_is_free"'))
    code, said = gate('apply')
    end(base.p)
    base = Base(timeout=0.5)
    open_gate(base)
    base.ask('timeout 0')
    ai = straight(200)
    until(lambda: limiter()['heard']['agent'] > 20, 20)

    def way(value):
        return spawn('setpriv', '--reuid=nobody', '--regid=nogroup', f'--groups={grp.getgrnam("aigate-robot").gr_gid}', 'env', 'AI_GATE_LOG_DIR=/tmp', RUN, 'robot',
                     'ros2', 'topic', 'pub', '-r', '20', '/way_is_free', 'std_msgs/msg/Bool', f'data: {value}', cwd='/tmp')
    moves = lambda: base.ask('state')['v'][0] == 0.2  # noqa: E731
    row('way', 'way_is_free is set, but nobody says it: the AI does not move the robot', code == 0 and 'New keys' in said and not until(moves, 2))
    p = way('false')
    row('way', 'it says false: the same', not until(moves, 5))
    end(p, signal.SIGKILL)
    p = way('true')
    row('control', 'it says true: the AI drives', until(moves, 10))
    t0 = time.monotonic()
    end(p, signal.SIGKILL)
    t = zero_after(base, t0, 2)
    row('way', 'it falls silent: zero', all_below([t], 0.6), seconds=t)
    end(ai)

    # An installation from before there was a limiter.
    lines, skip = [], False
    for x in config.read_text().replace('linear_x = 0.3', 'linear_x = 0.25').splitlines(keepends=True):
        skip = x.startswith(('[teleop]', '[limiter]')) if x[0] == '[' else skip
        if not skip and not x.startswith('base_cmd_vel'):
            lines.append(x)
    old = ''.join(lines)
    row('control', 'the old file has no settings of the limiter', 'idle_zeros' not in old and 'other_listeners' not in old and 'linear_x = 0.25' in old, said=old)
    config.write_text(old)
    code, said = gate('init')
    code2, said2 = gate('apply')
    new = config.read_text()
    row('upgrade', 'an old gate.toml gets the new settings and keeps the rest', not code and not code2 and 'idle_zeros = false' in new and 'linear_x = 0.25' in new
        and Path('/etc/ai-gate/gate.toml.old').read_text() == old, said=said + said2)
    end(base.p)


def core():
    """The socket of the later navigation core, with a program in its place and the limiter in the mode "navigate"."""
    sh('groupadd', '-f', 'core-test')
    for name in ('core-test', 'core-other'):
        sh('useradd', '--system', '--no-create-home', '--gid', 'core-test', name)
    uid, gid = pwd.getpwnam('core-test').pw_uid, grp.getgrnam('core-test').gr_gid
    d = Path('/run/core-test')
    d.mkdir()
    shutil.chown(d, 'aigate-limiter')
    settings = {'navigate': True, 'stamped': False, 'idle_zeros': False, 'limits': [0.3, 0.0, 0.8], 'core': {'socket': f'{d}/limiter.sock', 'uid': uid, 'gid': gid, 'hears': ['/test_status']},
                'topics': {'base': '/base/cmd_vel', 'teleop': '/cmd_vel_teleop', 'navigation': '/cmd_vel', 'agent': '/ai_gate/cmd_vel', 'way': ''}}
    (d / 'settings.json').write_text(json.dumps(settings))
    server = socket.socket(socket.AF_UNIX)
    server.bind(f'{d}/control.sock')
    server.listen()
    domain = '7'

    def ask(what):
        with socket.socket(socket.AF_UNIX) as c:
            c.settimeout(5)
            c.connect(f'{d}/control.sock')
            c.sendall(json.dumps({'do': what}).encode() + b'\n')
            return json.loads(c.makefile().readline())
    # As the account of the limiter, with the control socket as file descriptor 3, like the service manager does it.
    lim = spawn('bash', '-c', f'exec 3<&{server.fileno()}; exec "$@"', 'x', 'setpriv', f'--reuid={pwd.getpwnam("aigate-limiter").pw_uid}', f'--groups={gid}', '--',
                'env', f'AI_GATE_LOG_DIR={d}', RUN, 'open', 'env', f'ROS_DOMAIN_ID={domain}', 'python3', '/opt/ai-gate/limiter.py', d / 'settings.json',
                log='/tmp/limiter-navigate.log', pass_fds=[server.fileno()], cwd='/')
    base = Base(role='open', domain=domain, timeout=0, remap='/base/cmd_vel')
    row('control', 'the socket belongs to the limiter and the group of the core', until(lambda: Path(f'{d}/limiter.sock').exists(), 10)
        and sh('stat', '-c', '%U %G %a', f'{d}/limiter.sock').stdout.split() == ['aigate-limiter', 'core-test', '660'])
    nav = Device('/cmd_vel', role='open', domain=domain)

    def new_core(account='core-test', group='core-test'):
        c = Program(HERE / 'fake_core.py', f'{d}/limiter.sock', role=None, account=account, group=group)
        return c, c.line()
    CLEAR, DRIVE, STOP = ({'valid': v, 'clear': c, 'other': False} for v, c in ((True, True), (True, False), (False, False)))

    def driving():
        """The normal course of things: a new core, the AI has no goal, a person hands the robot over, a goal of the AI drives."""
        nav.send('quiet')
        c, said = new_core()
        c.tell(json.dumps(CLEAR))
        ok = until(lambda: ask('resume')['ok'], 3)
        c.tell(json.dumps(DRIVE))
        time.sleep(0.3)
        base.ask('reset')
        nav.send('0.5 20')
        moving = until(lambda: base.ask('state')['v'][0] == 0.3, 2)  # 0.5 is over the limit for the AI
        if not (said == 'connected' and ok and moving):
            raise RuntimeError(f'the base does not drive: {said}, {ok}, {moving}, {ask("status")}')
        time.sleep(0.3)
        return c

    def closed(c):
        return until(lambda: (c.line(0.2) or '') == 'closed', 2, 0)

    def case(name, do, limit, closes):
        times, shut = [], []
        for i in range(3):
            c = driving()
            time.sleep(0.017 * i)
            t0 = time.monotonic()
            do(c)
            times.append(zero_after(base, t0, 1.2))
            if closes is not None:
                shut.append(closed(c))
            c.end()
            time.sleep(0.2)
        row('core', name, all_below(times, limit) and all(s == closes for s in shut), seconds=times, connection_closed=shut)

    c = driving()
    row('control', 'a goal of the AI drives, within the limit of the AI', base.ask('state')['peak'][0] == 0.3)
    other, said = new_core()
    row('core', 'a second connection is closed', said == 'connected' and closed(other))
    time.sleep(0.7)
    row('core', '... and the first goes on', base.ask('state')['v'][0] == 0.3)
    c.end()

    nav.send('quiet')
    time.sleep(1)
    c, said = new_core(account='core-other')
    row('security', 'another account of the same group is not the core', said == 'connected' and closed(c))
    c, said = new_core(account='nobody', group='')
    row('security', 'an account outside the group cannot connect', said == 'PermissionError', said=said)

    case('the core says stop', lambda c: c.tell(json.dumps(STOP)), 0.15 + 0.1, None)
    case('the core is killed', lambda c: os.kill(c.p.pid, signal.SIGKILL), 0.15 + 0.05, None)
    case('the core hangs', lambda c: os.kill(c.p.pid, signal.SIGSTOP), 0.65, None)
    for name, text in (('too long', 'long 257'), ('not JSON', 'raw {"made": 1,'), ('a field is missing', 'raw {"made": 1, "valid": true, "clear": false}'),
                       ('a field too much', 'raw {"made": 1, "valid": true, "clear": false, "other": false, "x": 1}'),
                       ('a wrong type', 'raw {"made": 1, "valid": 1, "clear": false, "other": false}'), ('a list', 'raw [1, 2]'),
                       ('nested too deep', 'raw ' + '[' * 250)):
        case(f'{name}: the connection is closed', lambda c, text=text: c.tell(text), 0.15 + 0.05, True)
    case('the time is in the future: ignored', lambda c: c.tell(json.dumps({**DRIVE, 'late': -5})), 0.65, False)
    case('the time is old', lambda c: c.tell(json.dumps({**DRIVE, 'late': 1})), 0.65, False)

    c = driving()
    teleop = Device('/cmd_vel_teleop', role='open', domain=domain)
    teleop.send('-0.2 20')
    row('core', 'the limiter tells the core that a person has taken over', until(lambda: (c.line(0.2) or '') == '{"took": true}', 3, 0))
    teleop.send('quiet')
    time.sleep(1)
    row('core', 'the goal of the AI does not go on after that', base.ask('state')['v'] == STILL and ask('resume')['ok'] is False)
    c.tell(json.dumps(CLEAR))
    time.sleep(0.5)
    row('core', 'its speeds do not become the person\'s just because the goal has ended', base.ask('state')['v'] == STILL)
    nav.send('quiet')
    time.sleep(0.6)
    nav.send('0.5 20')
    time.sleep(1)
    row('core', 'after a pause neither, while the core sees nobody else\'s goal', base.ask('state')['v'] == STILL)
    c.tell(json.dumps({**CLEAR, 'other': True}))
    nav.send('quiet')
    time.sleep(0.6)
    nav.send('0.5 20')
    time.sleep(0.3)
    row('control', 'with somebody else\'s goal they are: the person drives, without the limit', base.ask('state')['v'][0] == 0.5)
    c.end()
    s = ask('status')
    row('control', 'the limiter ran all the time', lim.poll() is None and s['gaps'] == 0, longest=s['longest_gap_s'], log=Path('/tmp/limiter-navigate.log').read_text()[-600:])


def load(seconds=int(os.environ.get('LOAD_SECONDS', 600)), per_core=int(os.environ.get('LOAD_PER_CORE', 2))):
    """The computer is busy: does the limiter keep its period? Measured by itself, and by what arrives at a listener that is not slowed down."""
    base = Base(timeout=0.5)
    open_gate(base)
    sh('systemctl', 'restart', 'ai-gate-limiter.service')
    time.sleep(3)
    ear = Program(HERE / 'device.py', 'listen', 'ear', '/base/cmd_vel', log='/tmp/ear.log')
    sh('chrt', '-f', '-a', '-p', '50', ear.p.pid)
    nav = Device('/cmd_vel')
    nav.send('0.1 20')
    time.sleep(3)
    before, t0 = limiter(), time.monotonic()
    row('control', 'without load', before['gaps'] == 0, longest=before['longest_gap_s'])
    # Each as a service of its own: next to the limiter, with the same share of the CPU.
    busy = [spawn('systemd-run', '--quiet', '--collect', '--pipe', '--wait', f'--unit=busy-{i}', 'python3', '-c',
                  'x = bytearray(1 << 24)\nwhile 1:\n for i in range(0, 1 << 24, 4096): x[i] ^= 1') for i in range(per_core * os.cpu_count())]
    time.sleep(3)

    def cpu():
        n = [int(x) for x in Path('/proc/stat').read_text().splitlines()[0].split()[1:9]]
        return sum(n), n[3] + n[4]
    c0 = cpu()
    time.sleep(seconds)
    c1, t1 = cpu(), time.monotonic()
    used = 1 - (c1[1] - c0[1]) / (c1[0] - c0[0])
    after = limiter()
    for p in busy:
        end(p, signal.SIGKILL)
    sh('systemctl', 'stop', 'busy-*')
    times = [json.loads(x)[0] for x in Path('/tmp/ear.log').read_text().splitlines() if x[0] == '[']
    times = [t for t in times if t0 <= t <= t1]
    arrived = max(b - a for a, b in zip(times, times[1:]))
    row('load', f'{len(busy)} busy programs on {os.cpu_count()} cores for {seconds} s: the limiter never pauses for more than 0.15 s',
        after['pid'] == before['pid'] and after['gaps'] == 0 and after['longest_gap_s'] <= 0.15, longest=after['longest_gap_s'], gaps=after['gaps'])
    row('load', 'and that is what arrives', len(times) > 19 * (t1 - t0) and arrived <= 0.2, longest=round(arrived, 3), messages=len(times), expected=round(20 * (t1 - t0)))
    row('control', 'the programs did keep the computer busy', used > 0.97, cpu=round(used, 3))
    for p in (ear, nav):
        p.end()


if __name__ == '__main__':
    bypass.main({f.__name__: f for f in (faults, person, setup, core, load)})
