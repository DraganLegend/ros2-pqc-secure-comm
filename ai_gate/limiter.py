"""The last program before the base driver, and the only one that the base listens to:  limiter.py SETTINGS.json

Every PERIOD it sends one speed: of a person with the teleop device, else of the robot's own navigation, else of the AI, else zero.
Only motion that the AI causes is limited. When a person takes over, the AI stays blocked until a person says "ai-gate resume".

One thread and one loop. It polls, so that nothing that arrives can keep it from sending. Times are CLOCK_MONOTONIC at the moment
of reading; the time stamps in messages may come from another clock and are ignored.

The class Limiter holds the rules and knows neither ROS nor sockets. "navigate" is the mode for the navigation core (nav_core.py): the AI
then sends no speeds; the core says over a socket whether the robot's own navigation follows a goal of the AI. "ai-gate" does not install it yet.
"""
import json, math, os, signal, socket, stat, struct, sys, time
from pathlib import Path
from typing import NamedTuple

PERIOD = 0.05     # seconds between two outputs
GAP_S = 0.15      # a longer pause between two outputs is a fault: all that is known is then too old. Stop distances depend on it
INPUT_S = 0.30    # how long a speed, or "the way is free", counts; also the pause that separates two goals
LEASE_S = 0.50    # how long a word of the core counts, from the moment when the core made it
DEAF_S = 3.0      # so long may a thread of the DDS library not move although a message waits for it ...
CLOCK_S = 10.0    # ... and its thread with the clock in any case. After that the library counts as hanging
SWITCH_S = 5.0    # after so long with somebody else's goal, the speeds are no longer left over from the goal of the AI
AFTER_S = 0.5     # so long after the end of somebody else's goal its speeds still count, because the robot slows down
APART_S = 10.0    # so long may one of limiter and core see fewer of the robot's programs than the other. Normally they find each other within 5 s
NEW_S = 30.0      # not in the first seconds of a process: a program that has crashed stays visible for 20 s, but only to those who knew it
STILL_S = 1.0     # nobody restarts itself before the robot has stood still for so long ...
WORKS_S = 30.0    # ... or for so long, if it has moved in the meantime: then what is missing was not needed, and the next goal comes soon
X, Y, TURN = 0, 1, 5  # linear.x, linear.y, angular.z in a speed of six numbers
ZERO = (0.0,) * 6


class Lease(NamedTuple):
    """What the core says every 0.1 s."""
    made: float          # when the core decided it, not when it arrived
    valid: bool          # False = stop now
    clear: bool          # no goal of the AI is active, and none can still become active
    other: bool = False  # somebody else's goal is active: the only thing that lets speeds pass that are not the AI's
    sees: tuple = ()     # how many senders the core sees for each of the limiter's inputs, see Apart


class Input(NamedTuple):
    at: float
    speed: tuple
    frame: str = ''


def finite(values):
    return all(type(v) in (int, float) and math.isfinite(v) for v in values)


class Limiter:
    """`took`: the AI is blocked. True at the start, because nobody knows whether a person had the robot before the last crash.
    Only in the mode "navigate": `ended`: the speeds that the last goal of the AI left behind have ended. `free`: the speeds of the
    robot's own navigation that come now are somebody else's."""

    def __init__(self, limits, navigate=False, idle_zeros=False, veto=False):
        self.limits, self.navigate, self.idle_zeros, self.veto = dict(zip((X, Y, TURN), limits)), navigate, idle_zeros, veto
        self.took, self.why = True, 'the limiter has started; it does not know who had control before'
        self.person = self.auto = self.agent = self.way = None  # the latest input of each kind
        self.lease, self.free, self.ended = None, False, False
        self.moved = self.stray = None  # when a speed that was left over came last; since when such speeds come without a pause
        self.other = self.theirs = None  # since when somebody else's goal is active; when it last was
        self.cycle, self.settled, self.longest, self.gaps, self.blocks = None, None, 0.0, 0, 0
        self.speed, self.metres, self.radians = ZERO, 0.0, 0.0  # what the base got last, and how far all of it moves a base that obeys

    # ---- what comes in

    def stale(self, now):
        """May a message that is read now have waited since before a pause of this process? Then it must not be used. For GAP_S
        after the pause as well: the threads of DDS need a moment to hand over what waited in the sockets."""
        return self.cycle is not None and now - self.cycle > GAP_S + 1e-9 or self.settled is not None and now < self.settled

    def block(self, why):
        self.took, self.why, self.blocks = True, why, self.blocks + 1

    def on_teleop(self, now, speed, frame=''):
        """Normally every message counts, zero too: the device is silent unless the person holds its enabling switch.
        `idle_zeros` is for a device that always sends: only a speed counts, and letting go of the stick stops at once."""
        if self.idle_zeros and not any(speed):
            self.person = None
            return False
        self.person = Input(now, speed, frame)
        self.block('a person used the teleop device')
        return True

    def on_autonomy(self, now, speed, frame=''):
        """The robot's own navigation. Whose goal it follows, only the core knows."""
        self.release(now)
        if not any(speed) or not (self.auto and now - self.auto.at <= INPUT_S):
            self.stray = None
        if not self.free and any(speed):
            self.stray = now if self.stray is None else self.stray
            if now - self.stray > INPUT_S:  # not just the first speeds of a person's goal that the core has not reported yet
                self.ended = False
            if not self.ended:
                self.moved = now
        self.auto = Input(now, speed, frame)

    def on_agent(self, now, speed, frame=''):
        """What the interlock lets through."""
        self.agent = Input(now, speed, frame)

    def on_way(self, now, free):
        self.way = (now, free)

    def on_lease(self, now, lease, from_core):
        if from_core and lease.made <= now and (not self.lease or lease.made >= self.lease.made):
            if not lease.clear:
                self.free, self.ended, self.moved = False, False, now
            self.other = (now if self.other is None else self.other) if lease.other else None
            self.theirs = now if lease.other else self.theirs
            self.lease = lease

    def on_core_gone(self):
        """The next core has to say everything again."""
        self.lease, self.other, self.theirs, self.free, self.ended, self.moved = None, None, None, False, False, None

    def release(self, now):
        """Speeds count as somebody else's only while the core sees somebody else's goal. What nobody stands behind is a zero, however late
        it comes: the controller of Nav2 can begin long after the AI's goal has ended. And the end of that goal is not the end of its
        speeds: Nav2 slows down first, and after a crash its controller goes on. So these must have ended before, by INPUT_S of zeros or
        silence, or somebody else's goal must have been active for SWITCH_S."""
        self.moved = now if self.moved is None else self.moved
        theirs = self.theirs is not None and now - self.theirs <= AFTER_S
        if self.fresh(now) and self.lease.clear:
            self.ended = self.ended or now - self.moved > INPUT_S or self.other is not None and now - self.other > SWITCH_S
            self.free = self.ended and theirs

    def fresh(self, now):
        return bool(self.lease and self.lease.valid and now - self.lease.made <= LEASE_S)

    def hand_back(self, now, blocks=None):
        """A person gives the robot back to the AI. Returns None, or why not. `blocks`: only if nobody has blocked it since this count."""
        if blocks not in (None, self.blocks):
            return 'a person has taken the robot or has blocked the AI in the meantime'
        if self.person and now - self.person.at <= INPUT_S:
            return 'the teleop device is in use; let go of it first'
        if self.navigate and not (self.fresh(now) and self.lease.clear):
            return 'the navigation core does not say that the AI has no goal'
        self.took, self.why, self.auto, self.agent = False, '', None, None

    # ---- what goes out

    def source(self, now):
        """The first that is alive and may drive, and whether the AI caused it: (name, input, limited)."""
        def alive(x):
            return x and 0 <= now - x.at <= INPUT_S
        if alive(self.person):
            return 'teleop', self.person, False
        if alive(self.auto) and not self.navigate:
            return 'navigation', self.auto, False
        if alive(self.auto) and self.fresh(now) and (self.free if self.lease.clear else not self.took):
            return 'navigation', self.auto, not self.lease.clear
        if alive(self.agent) and not self.navigate and not self.took:
            return 'agent', self.agent, True
        return None, None, True

    def output(self, now):
        """Once per PERIOD, also without any input: (speed, frame) for the base."""
        since = min(now - self.cycle, 2 * GAP_S) if self.cycle is not None else 0.0  # the base has its own timeout
        speed, frame = self.choose(now)
        self.metres += math.hypot(*self.speed[:2]) * since
        self.radians += abs(self.speed[TURN]) * since
        self.speed = speed
        return speed, frame

    def choose(self, now):
        if self.cycle is not None:
            self.longest = max(self.longest, now - self.cycle)
            if now - self.cycle > GAP_S + 1e-9:
                self.on_core_gone()
                self.person = self.auto = self.agent = self.way = None
                self.gaps, self.settled = self.gaps + 1, now + GAP_S
        self.cycle = now
        self.release(now)
        _, source, limited = self.source(now)
        if source is None or not finite(source.speed):
            return ZERO, ''
        if not limited:  # what a person asks for is not the gate's business
            return source.speed, source.frame
        if self.veto and not (self.way and self.way[1] is True and 0 <= now - self.way[0] <= INPUT_S):
            return ZERO, ''
        # One factor for all axes, so that the curve stays the same. An axis with the limit 0 makes it 0. The other three are never used.
        scale = min([1.0, *(limit / abs(source.speed[i]) for i, limit in self.limits.items() if source.speed[i])])
        return tuple(source.speed[i] * scale if i in self.limits else 0.0 for i in range(6)), source.frame


# ---------------------------------------------------------------- sockets


def peer_uid(connection):
    return struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def accept(server):
    try:
        connection = server.accept()[0]
    except (BlockingIOError, ConnectionError):
        return None
    connection.setblocking(False)
    return connection


class Control:
    """Commands of root: one line of JSON in, one out. The service manager owns the socket, so it is there before this process is."""

    def __init__(self, server, answer):
        self.server, self.answer, self.open = server, answer, []
        server.setblocking(False)

    def serve(self, now):
        while len(self.open) < 4 and (connection := accept(self.server)):
            self.open.append((connection, now + 1, bytearray()))
        for item in list(self.open):
            connection, end, line = item
            try:
                part = connection.recv(1000)
                line += part
                if b'\n' in line:
                    self.reply(connection, bytes(line))
                elif part and len(line) < 1000 and now < end:
                    continue
            except BlockingIOError:
                if now < end:
                    continue
            except OSError:
                pass
            connection.close()
            self.open.remove(item)

    def reply(self, connection, line):
        try:
            request = json.loads(line)
        except ValueError:
            request = None
        try:
            waiting = connection.recv(1, socket.MSG_PEEK) != b''
        except BlockingIOError:
            waiting = True
        # Whoever has given up waiting was told that it did not work. A late "resume" would then surprise a person at the robot.
        if type(request) is dict and (waiting or request.get('do') == 'block'):
            connection.send(json.dumps(self.answer(request)).encode() + b'\n')


class Core:
    """The one connection of the navigation core. Anything unexpected ends it, and that means: the core is gone."""

    def __init__(self, path, uid, gid, rules):
        self.rules, self.uid, self.connection = rules, uid, None
        if os.path.exists(path):
            os.unlink(path)  # of the process before
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.server.bind(path)
        os.chown(path, -1, gid)
        os.chmod(path, 0o660)
        self.server.listen(4)
        self.server.setblocking(False)

    def drop(self):
        self.connection.close()
        self.connection = None
        self.rules.on_core_gone()

    def read(self, now):
        for _ in range(20):  # it sends one per 0.1 s; whatever is more than that waits
            if not self.connection:
                break
            try:
                data = self.connection.recv(257)
            except BlockingIOError:
                break
            except OSError:
                data = b''
            lease = self.parse(data)
            if lease:
                self.rules.on_lease(now, lease, True)
            else:
                self.drop()
        for _ in range(4):
            if new := accept(self.server):
                if self.connection or peer_uid(new) != self.uid:
                    new.close()
                else:
                    self.connection = new

    @staticmethod
    def parse(data):
        try:
            m = json.loads(data) if len(data) <= 256 else None
        except (ValueError, RecursionError):
            return None
        if type(m) is dict and set(m) == {'made', 'valid', 'clear', 'other', 'sees'} and type(m['made']) is int \
                and all(type(m[k]) is bool for k in ('valid', 'clear', 'other')) and 0 <= m['made'] < 2 ** 63 \
                and type(m['sees']) is list and all(type(n) is int for n in m['sees']):
            return Lease(m['made'] / 1e9, m['valid'], m['clear'], m['other'], tuple(m['sees']))

    def write(self, sees=()):
        """`sees`: how many senders the limiter sees for each input of the core, see Apart."""
        if self.connection:
            try:
                self.connection.send(json.dumps({'at': time.monotonic_ns(), 'took': self.rules.took, 'metres': round(self.rules.metres, 4),
                                                 'radians': round(self.rules.radians, 4), 'sees': sees}).encode())
            except BlockingIOError:
                pass  # it does not read; it has to notice that itself
            except OSError:
                self.drop()


def unread():
    """The UDP ports of this process where a message waits."""
    ports = set()
    for fd in map(int, os.listdir('/proc/self/fd')):
        try:
            if stat.S_ISSOCK(os.fstat(fd).st_mode):
                with socket.socket(fileno=os.dup(fd)) as s:
                    if s.family != socket.AF_UNIX and s.type == socket.SOCK_DGRAM:
                        s.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
                        ports.add(s.getsockname()[1])
        except OSError:
            pass  # nothing waits, or the descriptor has been closed in the meantime
    return ports


def at_work():
    """The threads of the DDS library that have something to do now: name -> (seconds that they may stand still, how much they have done).
    dds.udp.PORT reads one port, and may sleep while nothing arrives there. dds.ev.N has a clock, and wakes up at least every 2 s."""
    found, ports = {}, unread()
    for task in os.listdir('/proc/self/task'):
        try:
            name, _, port = Path(f'/proc/self/task/{task}/comm').read_text().strip().rpartition('.')
            if name == 'dds.ev' or name == 'dds.udp' and int(port) in ports:
                # Context switches and processor time: neither changes while a thread hangs, whatever arrives.
                switches = Path(f'/proc/self/task/{task}/status').read_text().split('voluntary_ctxt_switches', 1)[1]
                times = Path(f'/proc/self/task/{task}/stat').read_text().rpartition(')')[2].split()[11:13]
                found[f'{name}.{port}'] = CLOCK_S if name == 'dds.ev' else DEAF_S, (switches, *times)
        except (OSError, ValueError, IndexError):
            pass  # it has just ended, or it is none of these
    return found


class Ears:
    """The threads of the DDS library take the messages from the network. If one of them hangs, new devices are not found any more: this
    process would go on sending zeros and look healthy, but not hear a person either."""

    def __init__(self, at_work=at_work):
        self.at_work, self.asked, self.since = at_work, None, {}

    def deaf(self, now):
        """The name of a thread that hangs, or None. Looks once per second."""
        if self.asked is not None and now - self.asked < 1:
            return None
        if self.asked is None or now - self.asked > 2:
            self.since = {}  # this process itself was stopped; the library needs a moment too
        self.asked = now
        old, self.since = self.since, {}
        for name, (limit, done) in self.at_work().items():
            self.since[name] = old[name] if name in old and old[name][1] == done else (now, done)
            if now - self.since[name][0] > limit:
                return name


class Apart:
    """With SROS2, two programs that do not finish their introduction within about 2 s never hear each other again, and neither of them is told.
    That happens when the computer is busy, above all when all of Nav2 starts. If it happens between the limiter and the last node of Nav2, the
    robot does not move for anybody's goal. So limiter and core tell each other how many senders they see for what the other one listens to.
    Who sees fewer for long ends itself while the robot stands still; the new process introduces itself to everybody again."""

    def __init__(self, started):
        self.started, self.since, self.way, self.moved = started, None, None, started

    def missing(self, now, mine, other, way):
        """`mine`, `other`: what I see and what the other one sees, for the same names. `way`: grows while the base gets speeds."""
        if way != self.way:
            self.way, self.moved = way, now
        if not other or len(other) != len(mine) or all(m >= o for m, o in zip(mine, other)):
            self.since = None
            return False
        self.since = now if self.since is None else self.since
        still = WORKS_S if self.moved > self.since else STILL_S
        return now - self.since > APART_S and now - self.started > NEW_S and now - self.moved > still


def senders(node, names):
    """For each topic or service: how many programs this process sees that publish or offer it."""
    return [node.count_publishers(n) + node.count_services(n) for n in names]


# ---------------------------------------------------------------- program


def still_here(text=b'WATCHDOG=1'):
    """To the service manager, which ends this process if it does not hear that for too long."""
    path = os.environ.get('NOTIFY_SOCKET', '')
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        try:
            s.sendto(text, socket.MSG_DONTWAIT, path.replace('@', '\0', 1))
        except OSError:
            pass


def say(text):
    """To the journal. If that is stuck, the text is lost and not the time."""
    try:
        os.write(1, f'{text}\n'.encode())
    except OSError:
        pass


def main(path):
    with open(path) as f:
        c = json.load(f)
    os.set_blocking(1, False)
    import rclpy
    from geometry_msgs.msg import Twist, TwistStamped
    from rclpy.qos import QoSProfile, ReliabilityPolicy
    from std_msgs.msg import Bool
    topics, stamped = c['topics'], c['stamped']
    kind = TwistStamped if stamped else Twist
    rules = Limiter(c['limits'], c['navigate'], c['idle_zeros'], bool(topics['way']))
    heard = dict.fromkeys(('person', 'teleop', 'navigation', 'agent'), 0)  # person = the messages of teleop that counted

    rclpy.init(args=['x', '--ros-args', '--log-level', 'fatal', '--disable-rosout-logs', '--disable-external-lib-logs'],
               signal_handler_options=rclpy.signals.SignalHandlerOptions.NO)
    node = rclpy.create_node('ai_gate_limiter', start_parameter_services=False)
    pub = node.create_publisher(kind, topics['base'], 1)

    def on_speed(name, use):
        def on_message(now, m):
            t = m.twist if stamped else m
            counts = use(now, (t.linear.x, t.linear.y, t.linear.z, t.angular.x, t.angular.y, t.angular.z), m.header.frame_id if stamped else '')
            heard[name] += 1
            heard['person'] += bool(counts)
        return on_message
    inputs = [(topics['teleop'], kind, on_speed('teleop', rules.on_teleop)), (topics['navigation'], kind, on_speed('navigation', rules.on_autonomy))]
    if not c['navigate']:
        inputs.append((topics['agent'], kind, on_speed('agent', rules.on_agent)))
    if topics['way']:
        inputs.append((topics['way'], Bool, lambda now, m: rules.on_way(now, m.data)))
    # Nobody spins this node, so the callbacks are never called: the loop below takes the messages itself.
    newest = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
    inputs = [(node.create_subscription(type_, topic, lambda _: None, newest), use) for topic, type_, use in inputs]

    def take(sub):
        with sub.handle:
            got = sub.handle.take_message(sub.msg_type, sub.raw)
        return got[0] if got else None

    def send(speed, frame):
        m = kind()
        t = m.twist if stamped else m
        t.linear.x, t.linear.y, t.linear.z, t.angular.x, t.angular.y, t.angular.z = speed
        if stamped:
            m.header.stamp, m.header.frame_id = node.get_clock().now().to_msg(), frame or 'base_link'
        pub.publish(m)

    def answer(request):
        now, why = time.monotonic(), None
        if request.get('do') == 'block':
            rules.block(f'ai-gate block ({str(request.get("who"))[:50]}) {str(request.get("reason"))[:100]}'.strip())
        elif request.get('do') == 'resume':
            same = request.get('pid') in (None, os.getpid())
            why = rules.hand_back(now, request.get('blocks')) if same else 'the limiter was restarted in the meantime'
        elif request.get('do') != 'status':
            why = 'unknown command'
        return {'ok': why is None, 'error': why, 'mode': 'navigate' if c['navigate'] else 'velocity', 'blocked': rules.took, 'reason': rules.why,
                'source': rules.source(now)[0], 'heard': heard, 'longest_gap_s': round(rules.longest, 3), 'gaps': rules.gaps, 'blocks': rules.blocks, 'pid': os.getpid()}
    control = Control(socket.socket(fileno=3), answer)  # see sd_listen_fds(3)
    core = Core(c['core']['socket'], c['core']['uid'], c['core']['gid'], rules) if c['navigate'] else None

    ears, told = Ears(), 0.0
    apart, mine, sees = Apart(time.monotonic()), [topics['navigation'], topics['teleop']], []
    for_core = c['core']['hears'] if core else []
    ending = []
    signal.signal(signal.SIGTERM, lambda *_: ending.append(True))
    state, due = None, time.monotonic()
    while not ending:
        now = time.monotonic()
        for sub, use in inputs:
            m = take(sub)
            if m is not None and not rules.stale(now):
                use(now, m)
        if core:
            core.read(now)
        control.serve(now)
        now = time.monotonic()
        speed, frame = rules.output(now)
        if time.monotonic() - now <= GAP_S:  # otherwise stopped right here, and the speed is old
            send(speed, frame)
        if core:
            core.write(sees)
        if hangs := ears.deaf(now):
            raise RuntimeError(f'the thread {hangs} of the DDS library hangs')
        if now - told >= 1:
            still_here()
            told = now
            if core:
                sees = senders(node, for_core)
                here, there = senders(node, mine), rules.lease.sees if rules.lease else ()
                if apart.missing(now, here, there, rules.metres + rules.radians):
                    raise RuntimeError(f'does not see all that the core sees: {here} and {there} senders for {mine}')
        if state != (state := (rules.took, rules.gaps, bool(core and core.connection))):
            say(f'AI {"blocked: " + rules.why if state[0] else "allowed"}; pauses of this process: {state[1]}, longest {rules.longest:.3f} s'
                + (f'; core {"connected" if state[2] else "not connected"}' if core else ''))
        wait = due + PERIOD - time.monotonic()
        due += PERIOD - min(wait, 0)  # after a delay the rhythm starts again; no burst to catch up
        time.sleep(max(wait, 0))
    send(ZERO, '')


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except BaseException:  # not one step further in a state that nobody has thought of. The service manager starts a new one, blocked
        import traceback
        say(traceback.format_exc())
        os._exit(1)  # right here: afterwards Python would take the node apart, and a library that hangs would hold that up
    os._exit(0)  # DDS Security participants can take seconds to shut down
