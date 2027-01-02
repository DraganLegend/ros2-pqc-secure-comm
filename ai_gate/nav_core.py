"""The navigation core: the AI names a place, this program sends the robot there with Nav2 and watches it all the way:  nav_core.py SETTINGS.json

It is the only one that tells the limiter (limiter.py) whether the robot's own navigation may move the base, every CORE_S. No word from
it means zero. What it cannot see or does not understand is a reason to stop. It sends no speeds itself.

One thread and one loop. It polls, so that nothing that arrives can keep it from deciding. Times are CLOCK_MONOTONIC of this process;
the time stamps in messages may come from another clock and are ignored.

First the rules (Locator, Core): they know neither ROS nor files, and their text is the one of the design (review/agent-gate-architecture/motion).
Then requests, budget and files, then the one that puts them together (Navigator), and last what talks to ROS and to the limiter.
"""
import hashlib, json, math, os, re, signal, socket, struct, sys, threading, time, traceback, uuid
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

from limiter import AFTER_S, GAP_S, INPUT_S, LEASE_S, NEW_S, STILL_S, SWITCH_S, Apart, Control, Ears, Lease, say, senders, still_here  # noqa: F401 (the tests read them here)
from restart_navigation import due

CORE_S = 0.10        # period of this process. Seconds, like all of these
LINK_S = 2.0         # the entrance may be gone this long
SETTLE_S = 5.0       # an unanswered goal can still start for this long; a new navigation server has this long to report its goals
PART_S = 2.0         # this long after the agent's last goal and its last part: until then nobody else's navigation
CANCEL_S = 0.5       # a part that is left over is cancelled only after this long: a person's new goal may have taken it over
KEEP_S = 600.0       # ids of goals that are over are forgotten after this long
READY_S = 5.0        # "all of the navigation stack is up" counts for this long; the core asks every second
FIND_S = 10.0        # a new process may need so long to find the navigation stack
RESTART_S = 45.0     # blocked for this long: restart the navigation stack from outside. It came back by itself after 24 s at the latest
ASK_S = 1.0          # a question without an answer is asked again
SOURCE_S = 0.5       # laser and localisation must have arrived this recently, otherwise the localisation is not tracking
MAX_BYTES = 4096     # of a request
REMEMBER = 1000      # this many ids of requests, so that the same one is not done twice


class Limits(NamedTuple):
    v: float         # m/s, m/s^2, m, s
    w: float
    brake: float
    driver: float    # the base driver stops by itself when it has heard nothing for this long; math.inf = never
    pose_age: float  # oldest pose that still counts
    seconds: float
    distance: float
    error: float     # how wrong a position may be while Locator still trusts it


def reaction(limits) -> float:
    """How far the robot can go after it crossed a line, in the worst order of events: the pose is as old as allowed, the core
    looks one period later, dies before it can say stop, the limiter dies just before the lease runs out, the base driver
    notices that, the base brakes. A driver without a timeout makes this infinite, and then nothing ever starts."""
    late = limits.pose_age + CORE_S + LEASE_S + GAP_S + limits.driver
    return limits.v * late + limits.v ** 2 / (2 * limits.brake)


def finite(*values) -> bool:
    return all(type(v) in (int, float) and math.isfinite(v) for v in values)


# ---- is the position good enough?

class Fix(NamedTuple):
    """One position from the raw source, before any fusion, and what wheels and IMU said at that moment. An adapter per source
    fills it in. A source that cannot say `ok` or `map` leaves None there, and then the agent never moves."""
    at: float
    ok: bool         # the source says that it is tracking
    map: str         # which map the numbers belong to
    pose: tuple      # x, y, yaw in the map
    odom: tuple      # x, y, yaw from wheels and IMU
    travelled: float  # how far the wheels have rolled, turning on the spot included
    blind: float     # of that, since the source last corrected the position with its sensor. AMCL repeats its last correction
    sent: float = 0.0  # how far the speeds that the limiter let through would have rolled them, counted in the same way


class Trust(NamedTuple):
    """Design values; a robot needs its own."""
    jump: float = 0.10     # m: the position may disagree with wheels and IMU by this much, plus `drift` of the way; per source, see TRUST
    turn: float = 0.15     # rad: the same for the heading
    drift: float = 0.05    # error of wheels and IMU per metre
    window: float = 2.0    # m: compared with every trusted position this far back, otherwise a frozen one is never noticed
    blind: float = 1.0     # m: movement budget without a correction; until then the position is wheels and IMU, whatever it looks like
    steady: float = 2.0    # s: a position that came back must agree with wheels and IMU for this long,
    fixes: int = 5         # and this many times
    lost_m: float = 1.0    # the robot may move this far while lost, by wheels and IMU; after more only a person can say where it is
    lost_s: float = 30.0
    times: int = 3         # this many losses within `within` seconds need a person
    within: float = 600.0
    push: float = 0.10     # m: after speeds for this way have gone to the base,
    react: float = 0.5     # and this long for it to react,
    moved: float = 0.2     # the wheels must have reported at least this part of the way


# Per source, measured with the real Nav2 (DESIGN.md 7.4). A source that is not in here has not been measured and is not allowed.
TRUST = {'amcl': Trust(jump=0.20, turn=0.20), 'slam_toolbox': Trust(jump=0.10)}


class Locator:
    """look() returns None = trusted, or why not. Not trusted always means stop. Whether it may come back by itself is a second
    question: only if the map is the same and the new position is where wheels and IMU say it must be. `disk` is a dict that
    survives a crash of the core, so a crash does not open the lock."""

    def __init__(self, limits, map_id, disk, trust=Trust()):
        self.error, self.map, self.disk, self.trust = limits.error, map_id, disk, trust
        self.known, self.back, self.since = [], [], None  # trusted fixes; fixes since the position came back; lost since
        self.past = []  # the fixes of the last minute, for `stuck`
        if 'fix' not in disk:
            self.lock('nobody has confirmed the position yet')

    def lock(self, why):
        self.disk.setdefault('lock', why)

    def off(self, old, new):
        """`new` minus where `old` plus wheels and IMU puts it: x, y, yaw."""
        c, s = (f(old.pose[2] - old.odom[2]) for f in (math.cos, math.sin))
        dx, dy = new.odom[0] - old.odom[0], new.odom[1] - old.odom[1]
        return (new.pose[0] - old.pose[0] - c * dx + s * dy, new.pose[1] - old.pose[1] - s * dx - c * dy,
                math.remainder(new.pose[2] - old.pose[2] - new.odom[2] + old.odom[2], math.tau))

    def agrees(self, old, new, metres):
        x, y, yaw = self.off(old, new)
        way = new.travelled - old.travelled
        slack = self.trust.drift * way
        return way >= 0 and math.hypot(x, y) <= metres + slack and abs(yaw) <= self.trust.turn + slack

    def bad(self, fix, person=False):
        if fix is None or not finite(fix.at, *fix.pose, *fix.odom, fix.travelled, fix.blind, fix.sent):
            return 'no position'
        if fix.ok is not True:
            return 'localisation does not say that it is tracking'
        # A person who has compared the position is a correction as well: AMCL makes none while the robot stands.
        if not person and min(fix.blind, fix.travelled - self.disk.get('person', -math.inf)) > self.trust.blind:
            return 'too far without a correction of the position'
        return None

    def stuck(self, fix):
        """The base got speeds, and the wheels say that nothing moves. Then either the robot stands against something, or the wheel
        sensors hang and it does move: the position hangs with them, all agree, and Nav2 goes on for ever."""
        t = self.trust
        self.past = [f for f in self.past if fix.at - f.at <= 60.0] + [fix]
        early = [f for f in self.past if fix.at - f.at >= t.react]
        before = [f for f in early if early[-1].sent - f.sent >= t.push]
        return bool(before) and fix.travelled - before[-1].travelled < t.moved * (early[-1].sent - before[-1].sent)

    def trusted(self, fix):
        if not self.known or fix.travelled - self.known[-1].travelled >= 0.05:  # one per 5 cm is enough
            self.known = [f for f in self.known if fix.travelled - f.travelled <= self.trust.window] + [fix]
        self.disk['fix'] = fix  # the product writes it once a second
        self.back, self.since = [], None

    def look(self, now, fix):
        bad = self.bad(fix)
        if not bad and fix.map != self.map:
            self.lock('the map is not the one in the policy')
        if not bad and self.stuck(fix):
            self.lock('the wheels do not report the movement that was let through')
        if 'lock' in self.disk:
            self.known = []
            return self.disk['lock']
        t = self.trust
        if self.known:
            if not bad and all(self.agrees(f, fix, t.jump) for f in self.known):
                self.trusted(fix)
                return None
            self.known, self.since = [], now
            self.disk['losses'] = [x for x in self.disk.get('losses', []) if now - x <= t.within] + [now]
            if len(self.disk['losses']) >= t.times:
                self.lock('position lost again and again')
            return bad or 'position does not agree with wheels and IMU'
        # Lost, or the core has just started: that is the same, it knows where the robot was, not what happened since.
        last, self.since = self.disk['fix'], now if self.since is None else self.since
        if now - self.since > t.lost_s or not bad and not 0 <= fix.travelled - last.travelled <= t.lost_m:
            self.lock('position lost for too long')
        if bad or not all(self.agrees(f, fix, t.jump) for f in self.back):
            self.back = []
        if not bad:
            if not self.back or fix.at > self.back[-1].at:  # not the same one again
                self.back.append(fix)
            if fix.at - self.back[0].at >= t.steady and len(self.back) >= t.fixes:
                # A wrong loop closure is steady as well, but somewhere else. All jumps since a person has looked count together:
                # the margin at the edge of the area contains `error` once, not once for every jump.
                jumps = [a + b for a, b in zip(self.disk.get('jumps', (0.0, 0.0, 0.0)), self.off(last, fix))]
                if self.agrees(last, fix, self.error) and math.hypot(*jumps[:2]) <= self.error and abs(jumps[2]) <= t.turn:
                    self.disk['jumps'] = jumps
                    self.trusted(fix)
                    return self.disk.get('lock')
                self.lock('position came back somewhere else')
        return 'position is not trusted again yet'

    def confirm(self, fix):
        """A person at the robot has compared the position on the screen with the real one."""
        if self.bad(fix, person=True) or fix.map != self.map:
            return False
        self.disk.clear()
        self.disk['person'] = fix.travelled
        self.known, self.past = [], []
        self.trusted(fix)
        return True


# ---- does the agent's goal go on?

class Goal(NamedTuple):
    id: str
    started: float
    travelled: float  # odometer at the start
    server: object    # which navigation server got it


ACCEPTED, REJECTED, UNKNOWN, ENDED = range(4)  # return codes of action_msgs/srv/CancelGoal


class Core:
    """`disk` is a list that survives a crash; every id is in it before the goal is sent.

    What `seen` holds: server = GID of the publisher of the navigate_to_pose status that appeared last, None = none. A crashed one stays
    visible for 20 s, so there can be two: a new one counts at once, and everything that the old one said is dropped.
    ready = when the core asked the question to which the lifecycle manager answered that all of its nodes are active; None = no such answer.
    active = ids that this server lists as active, None = it has not sent any status; Nav2 sends none before its first goal. With
    several actions: None while one of them has sent nothing, and SETTLE_S after the start what the others have said. The
    active goals of other actions that only a person starts (navigate_through_poses, follow_waypoints, dock_robot) count as well.
    ended = ids that it lists as ended. parts = the active ids of the actions underneath that move the robot (follow_path, spin,
    backup, ...), None = no status yet. Those go on, or even begin, after the goal above them has ended. They come from other processes,
    each with its own GID: a new `server` changes nothing about them, they are gone only when their own publisher is gone. lost = what Locator says. The other names speak for themselves."""

    def __init__(self, limits, inside, disk):
        self.limits, self.inside, self.disk, self.goal = limits, inside, disk, None
        self.sent, self.first = {}, None        # when each goal was sent, and when this process looked for the first time
        self.server, self.since = None, None    # the navigation server, and since when it is there
        self.accepted, self.over = set(), set()
        self.parts, self.known = {}, set()      # parts of our goals, first seen when; all parts seen
        self.well = None                        # when navigation could last be used, see restart()
        self.latest, self.drove = None, -math.inf  # when we last had a goal; when a part of ours was last active

    def look(self, now, seen):
        self.first = now if self.first is None else self.first
        if seen['server'] != self.server:
            self.server, self.since = seen['server'], now
        self.accepted |= (seen['active'] or set()) & set(self.disk)
        self.over |= seen['ended'] & set(self.disk)
        active, parts = seen['active'] or set(), seen['parts'] or set()
        if self.latest is None or self.goal or not self.settled() or active & set(self.disk):
            self.latest = now
        # A new part is ours if it can come from our goal: that one is the last that Nav2 had, and it was there SETTLE_S ago or less.
        if not active - set(self.disk) and now - self.latest <= SETTLE_S:
            self.parts.update(dict.fromkeys(parts - self.known, now))
        self.known |= parts
        self.drove = now if parts & set(self.parts) else self.drove
        self.disk[:] = [i for i in self.disk if i not in self.over or now - self.sent.get(i, self.first) <= KEEP_S]

    def up(self, now, seen):
        """All of the navigation stack is there, since the last change of its server. While it starts, it sends speeds for no goal."""
        return seen['server'] is not None and seen['ready'] is not None and seen['ready'] >= self.since and now - seen['ready'] <= READY_S

    def restart(self, now, seen):
        """True = somebody outside has to kill and start all of the navigation stack: it does not come back, or it neither ends a goal
        of ours nor answers. Its own lifecycle manager can wait for ever. Call it after tick()."""
        others = (self.active(now, seen) or set()) - set(self.disk)
        if self.well is None or self.up(now, seen) and (self.goal or others or self.settled()):
            self.well = now
        if now - self.well <= RESTART_S:
            return False
        self.well = now  # the next one has as much time
        return True

    def go_on(self, now, well):
        """This process follows one that has ended itself. The time without navigation goes on, or nobody would restart it from outside as long as
        the core starts again and again. But first this process has to find it."""
        if finite(well) and now - well >= 0:
            self.well = max(well, now - RESTART_S + FIND_S)

    def active(self, now, seen):
        """Ids of the active goals; None = nobody can say. A server that is silent for SETTLE_S counts as one without a goal: an
        assumption, wrong if this process cannot hear it. Then the robot stands, also for a person, until the core has subscribed again."""
        if seen['server'] is None or None in (seen['active'], seen['parts']) and now - self.since <= SETTLE_S:
            return None
        return seen['active'] or set()

    def start(self, now, goal_id, seen):
        """None = send the goal, but only after the lease of the tick that follows has gone to the limiter: until then the
        limiter still believes that the agent has no goal. Otherwise the reason why not."""
        self.look(now, seen)
        goal = Goal(goal_id, now, seen['travelled'], seen['server'])
        if not goal_id.strip('0'):
            return 'this id means "all goals" when it is cancelled'
        why = 'busy' if self.active(now, seen) or seen['parts'] or not self.settled() else self.wrong(now, seen, goal)  # the same checks as for a running goal
        if not why:
            self.disk.append(goal_id)
            self.goal, self.sent[goal_id] = goal, now
        return why

    def answer(self, asked, goal_id, code):
        """The cancel service answered a question from the time `asked`. It also knows ids of which no status is left. "Unknown"
        is not enough while the goal may still be on its way to the server."""
        late = asked - self.sent.get(goal_id, self.first) > SETTLE_S
        if code == ENDED or code == UNKNOWN and (goal_id in self.accepted or late):
            self.over.add(goal_id)

    def settled(self):
        """No goal of ours is active or can still start."""
        return set(self.disk) <= self.over

    def wrong(self, now, seen, goal):
        """The first reason to stop, or None. Written so that a missing value or NaN is a reason."""
        if seen['estop'] is not False:
            return 'E-stop'
        active = self.active(now, seen)
        if active is None:
            return 'the navigation stack has not said which goals are active'
        if not self.up(now, seen):
            return 'the navigation stack is not up'
        if active & set(self.disk) - ({goal.id} if goal else set()):
            return 'a goal of ours that nobody stands behind'
        if not goal:
            return None  # somebody else's goal, or none: not the agent's motion
        if goal.id not in self.accepted and not now - goal.started <= SETTLE_S:
            return 'no answer to the goal'
        if seen['server'] != goal.server:
            return 'the navigation stack was restarted'
        if seen['took'] is not False:
            return 'a person has control'
        if not (finite(seen['link']) and now - seen['link'] <= LINK_S):
            return 'entrance is gone'
        if seen['lost'] is not None:
            return seen['lost']
        if not (finite(seen['pose_at'], *seen['pose']) and 0 <= now - seen['pose_at'] <= self.limits.pose_age):
            return 'pose is too old'
        if not self.inside(*seen['pose'], reaction(self.limits) + self.limits.error):
            return 'too close to the edge of the area'
        if not (finite(seen['speed']) and abs(seen['speed']) <= self.limits.v * 1.1):
            return 'too fast'
        if not now - goal.started <= self.limits.seconds:
            return 'took too long'
        if not seen['travelled'] - goal.travelled <= self.limits.distance:
            return 'went too far'
        return None

    def tick(self, now, seen):
        """Every CORE_S, in the same loop that takes the decisions. Returns (lease, ids to cancel, reason). The ids go to the
        cancel service of their action one by one, and its answers to answer(): that stops a goal, and it is also the question whether it exists."""
        self.look(now, seen)
        if self.goal and self.goal.id in self.over:
            self.goal = None
        why = self.wrong(now, seen, self.goal)
        if why:
            self.goal = None  # it stays on disk, so it is refused until the navigation stack says that it has ended
        active = self.active(now, seen) or set()
        stray = (active | set(self.disk) - self.over) & set(self.disk) - ({self.goal.id} if self.goal else set())
        left = (seen['parts'] or set()) & set(self.parts)  # without a goal: it has ended, the robot may still drive
        other = bool(active - set(self.disk))
        clear = not why and not self.goal and not stray and now - max(self.latest, self.drove) > PART_S
        # Nav2 goes on with the same part for up to a second when a new goal replaces the old one. If we cancelled it then, the
        # person's goal would end as "succeeded" on the spot. The limiter holds the robot in any case.
        if not other:
            stray |= {p for p in left if now - max(self.latest, self.parts[p]) > CANCEL_S}
        return Lease(now, clear or bool(self.goal) and not stray, clear, other), stray, why


# ---------------------------------------------------------------- requests


class Refuse(Exception):
    pass


def need(ok, why):
    if not ok:
        raise Refuse(why)


def number(v, low=-math.inf, high=math.inf):
    return finite(v) and low <= v <= high


def parse(raw):
    """One JSON object. Whatever two readers could understand in different ways is refused."""
    def pairs(items):
        need(len(items) == len(dict(items)), 'json: duplicate key')
        return dict(items)

    def constant(_):
        raise Refuse('json: NaN or Infinity')

    def integer(s):
        need(len(s) <= 17 and abs(int(s)) < 2 ** 53, 'json: integer too big')
        return int(s)

    def real(s):
        need(math.isfinite(float(s)), 'json: number too big')
        return float(s)
    try:
        need(len(raw.encode()) <= MAX_BYTES, 'size')
        m = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant, parse_int=integer, parse_float=real)
    except (ValueError, RecursionError):
        raise Refuse('json') from None
    need(type(m) is dict, 'json: not an object')
    return m


def request(raw, places):
    """What the AI may say: ('navigate', id, place), ('stop', None, None) or ('status', None, None)."""
    try:
        m = parse(raw)
    except Refuse:
        try:
            m = json.loads(raw[:MAX_BYTES])
        except (ValueError, RecursionError):
            m = None
        if type(m) is not dict or m.get('do') != 'stop':
            raise
    what = m.get('do')
    if what == 'stop':  # whatever else is in there: nothing may be in the way of a stop
        return 'stop', None, None
    need(type(what) is str and what in ('navigate', 'status'), 'do: unknown')
    need(set(m) == ({'do', 'id', 'to'} if what == 'navigate' else {'do'}), 'fields: unknown or missing')
    if what == 'status':
        return 'status', None, None
    need(type(m['id']) is str and re.fullmatch('[A-Za-z0-9_-]{1,64}', m['id']), 'id: 1 to 64 letters, digits, - or _')
    need(type(m['to']) is str and m['to'] in places, 'to: no such place')
    return 'navigate', m['id'], m['to']


def inside(polygon, x, y, gap):
    """Exact. True if the point is inside and farther than `gap` from every edge."""
    x, y, gap2, odd = Fraction(x), Fraction(y), Fraction(gap) ** 2, False
    corners = [(Fraction(a), Fraction(b)) for a, b in polygon]
    for (x1, y1), (x2, y2) in zip(corners, corners[1:] + corners[:1]):
        dx, dy = x2 - x1, y2 - y1
        t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        if (x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2 <= gap2:
            return False
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * dx / dy:
            odd = not odd
    return odd


class Budget:
    """Sliding windows. A motion is charged with all that it may use when it starts, and with what it did use when it has ended."""

    def __init__(self, windows, done=()):
        self.windows, self.done, self.open = windows, list(done), None  # done: (when, cost)

    def charge(self, now, distance, seconds):
        need(self.open is None, 'busy')
        cost = {'distance': distance, 'seconds': seconds, 'actions': 1}
        self.done = [(t, c) for t, c in self.done if now - t < max(w['window'] for w in self.windows)]
        for w in self.windows:
            for k in cost:
                need(math.fsum(c[k] for t, c in self.done if now - t < w['window']) + cost[k] <= w[k], f'budget: {k} in {w["window"]:g} s')
        self.open = (now, cost)

    def settle(self, now, distance, seconds):
        """A measurement that makes no sense leaves the charge as it was."""
        if self.open:
            used = {'distance': distance, 'seconds': seconds, 'actions': 1}
            self.done.append((now, {k: v if number(v, 0) else self.open[1][k] for k, v in used.items()}))
            self.open = None


# ---------------------------------------------------------------- settings


class Bad(Exception):
    pass


def settings(c):
    """Checks everything once, at the start. A setting that is missing or that nobody knows is an error, not a default."""
    def want(ok, why):
        if not ok:
            raise Bad(why)

    def keys(d, where, names):
        want(type(d) is dict and set(d) == set(names.split()), f'{where}: must have exactly {names}')
    keys(c, 'settings', 'limiter hears state run entrance restart topics actions ready frames robot localisation map goal budget')
    want(all(type(c[k]) is str and c[k].startswith('/') for k in ('limiter', 'state', 'run', 'ready')) and type(c['restart']) is bool, 'paths, ready or restart')
    want(type(c['entrance']) is int and c['entrance'] >= 0, 'entrance: must be the number of its account')
    keys(c['topics'], 'topics', 'request status odom tf scan corrected map estop')
    keys(c['actions'], 'actions', 'goal parts others')
    keys(c['frames'], 'frames', 'map odom')
    keys(c['robot'], 'robot', 'speed turn brake driver_s radius turn_radius')
    keys(c['localisation'], 'localisation', 'source error pose_age')
    keys(c['map'], 'map', 'id allowed places')
    keys(c['goal'], 'goal', 'seconds distance')
    names = [*(v for k, v in c['topics'].items() if v or k != 'estop'), c['ready'], c['actions']['goal'], *c['actions']['parts'], *c['actions']['others']]
    want(type(c['hears']) is list and c['hears'] and all(type(n) is str and n.startswith('/') for n in c['hears']), 'hears: the topics with speeds that the limiter listens to')
    want(all(type(n) is str and re.fullmatch(r'(/[A-Za-z_][A-Za-z0-9_]*)+', n) for n in names) and len(set(names)) == len(names), 'names: absolute, and each only once')
    want(c['actions']['parts'] and c['actions']['others'], 'actions: parts and others must not be empty')
    r, where = c['robot'], c['localisation']
    want(all(number(r[k], 0.001, 1000) for k in r), 'robot: every number must be above 0, and driver_s finite: a base that does not stop by itself is not allowed')
    want(where['source'] == 'amcl', 'localisation: only amcl has been measured')  # see TRUST
    want(number(where['error'], 2 * TRUST[where['source']].jump, 2) and number(where['pose_age'], 0.1, 2), 'localisation: error or pose_age')
    want(all(number(v, 0.1, 100000) for v in c['goal'].values()), 'goal')
    want(type(c['budget']) is list and c['budget'], 'budget: empty')
    for w in c['budget']:
        keys(w, 'budget', 'window distance seconds actions')
        want(all(number(v, 0) for v in w.values()) and w['window'] > 0, 'budget: numbers')
    limits = Limits(r['speed'], r['turn'], r['brake'], r['driver_s'], where['pose_age'], c['goal']['seconds'], c['goal']['distance'], where['error'])
    area, places = c['map']['allowed'], c['map']['places']
    want(type(c['map']['id']) is str and re.fullmatch('[0-9a-f]{16}', c['map']['id']), 'map.id: 16 hexadecimal digits; "status" shows the one of the current map')
    want(type(area) is list and 3 <= len(area) <= 100 and all(type(p) is list and len(p) == 2 and all(map(number, p)) for p in area)
         and all(a != b for a, b in zip(area, area[1:] + area[:1])), 'map.allowed: 3 to 100 corners')
    want(type(places) is dict and 0 < len(places) <= 200, 'map.places')
    gap = reaction(limits) + limits.error + r['radius']
    for name, at in places.items():
        want(re.fullmatch('[A-Za-z0-9_-]{1,64}', name) and type(at) is list and len(at) == 3 and all(map(number, at)), f'place {name}: must be [x, y, yaw]')
        want(inside(area, at[0], at[1], gap), f'place {name}: less than {gap:.2f} m from the edge of the allowed area, or outside')
    return limits


def rights(c):
    """What the identity of the core may do in SROS2: topics to publish, topics to read, services to call. Of the parts and of the actions of
    others it reads the status, and it can cancel a part; it can send a goal only to the one action. No speed."""
    a, t = c['actions'], c['topics']
    status = [x + '/_action/status' for x in (a['goal'], *a['parts'], *a['others'])]
    return ([t['status'], '/parameter_events'], [*(v for k, v in t.items() if v and k != 'status'), *status],
            [c['ready'], a['goal'] + '/_action/send_goal', *(x + '/_action/cancel_goal' for x in (a['goal'], *a['parts']))])


def hears(c):
    """What the core listens to, for the limiter: see Apart there. The service stands for the lifecycle manager of Nav2."""
    return [*rights(c)[1], c['ready']]


# ---------------------------------------------------------------- files


def boot():
    return Path('/proc/sys/kernel/random/boot_id').read_text().strip()


class Files:
    """What has to survive a crash of this process. `ids`: the goals that may still be active; if they are lost, a goal of the AI looks like one
    of a person, so an unreadable file is an error for a person to look at. `position`: if that is lost, a person confirms it again.

    work() writes, in a thread of its own: a disk can need longer for that than a lease is valid. It does not wait until the position is
    on the disk itself: that only matters if the computer loses its power, and after a start of the computer a person confirms it anyway."""

    def __init__(self, folder, now, wall, boot_id):
        self.folder, self.errors, self.boot = Path(folder), {}, boot_id
        self.todo, self.lines, self.number, self.done, self.more = {}, [], 0, {}, threading.Condition()  # done: name -> number of what is on the disk
        try:
            m = json.loads((self.folder / 'goals.json').read_text())
        except FileNotFoundError:
            m = {'ids': [], 'requests': [], 'budget': []}
        self.ids, self.requests = m['ids'], m['requests']
        self.budget = [(now - max(0.0, wall - at), cost) for at, cost in m['budget']]
        try:
            m = json.loads((self.folder / 'position.json').read_text())
            f = m['position']['fix']
            m['position']['fix'] = Fix(*(tuple(v) if type(v) is list else v for v in f))
            self.position, self.odometry, self.corrected = m['position'], m['odometry'], m.get('corrected')
            if m['boot'] != boot_id:
                self.position.setdefault('lock', 'the computer was started again; nobody has confirmed the position since')
        except (OSError, ValueError, LookupError, TypeError):
            self.position, self.odometry, self.corrected = {}, None, None  # Locator then asks for a person
        self.saved = self.marks()

    def marks(self):
        return {k: v for k, v in self.position.items() if k != 'fix'}

    def write(self, name, m, sure):
        """Returns the number of this content, see on_disk(). Of several that wait only the last one is written."""
        text = json.dumps(m)
        with self.more:
            self.number += 1
            self.todo[name] = self.number, text, sure
            self.more.notify()
            return self.number

    def on_disk(self, name, number):
        return self.done.get(name, 0) >= number

    def work(self, wait=None):
        """Writes what there is. main() has a thread that does only this."""
        with self.more:
            if not self.todo and not self.lines:
                self.more.wait(wait)
            todo, self.todo, lines, self.lines = self.todo, {}, self.lines, []
        for name, (number, text, sure) in todo.items():
            tmp = self.folder / (name + '.new')
            try:
                with open(tmp, 'w') as f:
                    f.write(text)
                    if sure:
                        f.flush()
                        os.fsync(f.fileno())
                os.replace(tmp, self.folder / name)
            except OSError as e:
                self.errors = {**self.errors, name: str(e)}
                continue
            self.done[name] = number
            self.errors = {k: v for k, v in self.errors.items() if k != name}
        if lines:
            self.append(lines)

    @property
    def error(self):
        return 'the core cannot write its files' if self.errors else None

    def save_goals(self, now, wall, budget):
        """The goal is sent when this is on the disk. An open charge is written as if it were used up: that is what counts if this process ends now."""
        done = [*budget.done, *([budget.open] if budget.open else [])]
        return self.write('goals.json', {'ids': self.ids, 'requests': self.requests, 'budget': [(wall - (now - t), c) for t, c in done]}, True)

    def save_position(self, odometry, corrected):
        """Once a second, and at once when a lock or a loss is new. `odometry`: who published it, `corrected`: which correction was the last, see Amcl."""
        if 'fix' in self.position:
            self.write('position.json', {'boot': self.boot, 'odometry': odometry, 'corrected': corrected, 'position': self.position}, False)
            self.saved = self.marks()

    def log(self, wall, **what):
        """One line per event."""
        with self.more:
            self.lines = [*self.lines[-1000:], json.dumps({'time': round(wall, 3), **what}) + '\n']
            self.more.notify()

    def append(self, lines):
        """Two files, so that it cannot fill the disk."""
        try:
            path = self.folder / 'log.jsonl'
            if path.exists() and path.stat().st_size > 5_000_000:
                os.replace(path, self.folder / 'log.1.jsonl')
            with open(path, 'a') as f:
                f.writelines(lines)
            self.errors = {k: v for k, v in self.errors.items() if k != 'log'}
        except OSError as e:
            self.errors = {**self.errors, 'log': str(e)}


# ---------------------------------------------------------------- what comes from ROS, without ROS


class Watch:
    """What the status topic of one action says. A publisher that was killed stays visible for about 20 s, so for a while there can be two.
    `keep`: what the old one said counts until it is gone. That is for the parts that move the robot; for the others the new one counts at once."""

    def __init__(self, keep=False):
        self.keep, self.known, self.now, self.last, self.many = keep, set(), None, None, None
        self.active, self.ended, self.before = None, {}, {}  # ids; id -> how it ended; publisher -> ids

    def look(self, now, there):
        """`there`: the publishers that are visible. True = make a new subscription, so that only those that live send their last status."""
        there, was = set(there), self.now
        self.many = (now if self.many is None else self.many) if len(there) > 1 else None
        new = there - self.known
        if new and (self.keep or self.now or len(new) == 1):  # of several at the first look nobody knows which one is dead; then wait
            if self.now and self.active:
                self.before[self.now] = self.active
            self.now = self.last = sorted(new)[-1]
            self.known |= there
        elif self.now not in there:
            self.now = self.last if self.last in there else None  # never an older one
        self.before = {g: ids for g, ids in self.before.items() if g in there and self.keep}
        if self.now != was:
            self.active, self.ended = None, {}
        return self.now != was and self.now is not None

    def on_status(self, items):
        self.active = {i for i, code in items if 0 <= code <= 3}  # unknown, accepted, executing, cancelling
        self.ended = {i: code for i, code in items if 4 <= code <= 6}  # succeeded, cancelled, aborted

    def ids(self):
        return (self.active or set()).union(*self.before.values())


class Amcl:
    """Turns the localisation of Nav2 (AMCL) and the odometry into a Fix. AMCL does not say whether it is tracking. In its place: laser and
    map->odom keep arriving; everything else is the business of Locator, which has been measured with this source."""

    def __init__(self, turn_radius, old=None, odometry=None, corrected=None):
        """All but the first come from the file: the last fix, who published the odometry, and the time stamp of the last correction."""
        self.radius, self.odometry, self.corrected = turn_radius, odometry, corrected
        self.correctors, self.repeats, self.rolled = set(), True, 0.0  # rolled: since that file was written
        self.travelled, self.blind = (old.travelled, old.blind) if old else (0.0, 0.0)
        self.odom, self.odom_at = old.odom if old else None, None
        self.speed = self.shift = self.shift_at = self.scan_at = self.map = None
        self.sent = 0.0

    def on_publishers(self, there):
        """The odometry starts anywhere after a new start of its publisher, and the pose would jump with it unseen."""
        if there:
            if self.odometry is not None and set(there) - set(self.odometry):
                self.travelled -= 1000.0  # Locator refuses a way that goes back, and asks for a person
            self.odometry = sorted(there)

    def on_odom(self, at, pose, speed):
        if self.odom:
            way = math.dist(pose[:2], self.odom[:2])
            step = way + self.radius * abs(math.remainder(pose[2] - self.odom[2], math.tau))
            if self.odom_at is not None and not way <= 0.3 + 3.0 * (at - self.odom_at):
                self.travelled -= 1000.0
            elif math.isfinite(step):
                self.travelled, self.blind, self.rolled = self.travelled + step, self.blind + step, self.rolled + step
        self.odom, self.odom_at, self.speed = pose, at, speed

    def on_shift(self, at, shift):
        self.shift, self.shift_at = shift, at

    def on_scan(self, at):
        self.scan_at = at

    def on_correctors(self, there):
        """Who publishes the corrections. The first one from somebody new is a repetition: AMCL gives its last one to everybody who comes later."""
        self.repeats = self.repeats or bool(set(there) - self.correctors)
        self.correctors = set(there)

    def on_corrected(self, stamp):
        """`stamp` only says whether it is the same correction as before; it is no time here. A repetition with another stamp than the one in the
        file was made while this process was away, nobody knows when: then the robot has at most rolled what it did since the file."""
        if not self.repeats:
            self.blind = 0.0
        elif self.corrected is not None and stamp != self.corrected:
            self.blind = min(self.blind, self.rolled)
        self.corrected, self.repeats = stamp, False

    def fix(self, now):
        if None in (self.odom_at, self.shift_at, self.map):
            return None
        (x, y, turn), (ox, oy, oturn) = self.shift, self.odom
        c, s = math.cos(turn), math.sin(turn)
        ok = now - self.shift_at <= SOURCE_S and self.scan_at is not None and now - self.scan_at <= SOURCE_S
        return Fix(min(self.odom_at, self.shift_at), ok, self.map, (x + c * ox - s * oy, y + s * ox + c * oy, math.remainder(turn + oturn, math.tau)),
                   self.odom, self.travelled, self.blind, self.sent)


# ---------------------------------------------------------------- all together


class Navigator:
    """One tick: look, take the requests of the AI, decide, tell the limiter; then talk to Nav2. `out` does what goes out: lease(lease),
    goal(id, place) and cancel(action, id), both False = not possible now, and restart()."""

    def __init__(self, c, files, out, now, wall=time.time):
        self.c, self.files, self.out, self.wall, limits = c, files, out, wall, settings(c)
        area, radius = c['map']['allowed'], c['robot']['radius']
        self.core = Core(limits, lambda x, y, gap: inside(area, x, y, gap + radius), files.ids)
        self.place = Amcl(c['robot']['turn_radius'], files.position.get('fix'), files.odometry, files.corrected)
        self.locator = Locator(limits, c['map']['id'], files.position, TRUST[c['localisation']['source']])
        self.budget = Budget(c['budget'], files.budget)
        self.goal = c['actions']['goal']
        self.goals = [self.goal, *c['actions']['others']]
        self.watch = {a: Watch(a in c['actions']['parts']) for a in (self.goal, *c['actions']['parts'], *c['actions']['others'])}
        self.server_since, self.server = now, None
        self.ready = self.link = self.took = self.estop = None
        self.took_at = -math.inf
        self.answers = []        # when the limiter made its last answers
        self.asked, self.job, self.told = {}, None, {'goal': None, 'refused': None}
        self.now, self.seen, self.fix, self.lost, self.why = now, None, None, None, None
        self.changed, self.saved, self.refused, self.hint = True, -math.inf, {}, None
        self.restarts = []       # when it has asked for a restart of Nav2 from outside
        self.longest = 0.0       # between two ticks
        self.silent, self.pause = None, 1.0  # since when Nav2 must have said something about a goal; see unheard()

    # ---- what comes in, apart from watch and place

    def on_limiter(self, now, made, took):
        self.took, self.took_at, self.answers = took, now, [*self.answers[-3:], made]

    def on_limiter_gone(self):
        self.took, self.answers = None, []

    def on_ready(self, asked, yes):
        """An answer of the lifecycle manager of Nav2 to the question from the time `asked`."""
        if self.ready is None or asked >= self.ready:
            self.ready = asked if yes else None

    def on_goal_answer(self, goal_id, accepted):
        (self.core.accepted if accepted else self.core.over).add(goal_id)

    def on_cancel_answer(self, asked, goal_id, code):
        self.core.answer(asked, goal_id, code)

    def unheard(self, now):
        """True = make new subscriptions to the status of all goals. A part is active or Nav2 has accepted a goal of ours, but no goal is seen that
        it could come from. Then the core may not hear one: that has happened after a start, as it does between the nodes of Nav2 itself. The
        limiter lets no goal of a person pass until it is heard. A part that Nav2 leaves behind looks the same; then this does no harm. Not in the
        first SETTLE_S, in which nobody drives anyway: everybody is still looking for everybody else."""
        active = self.core.active(now, self.seen) if self.seen else None
        if active is None or active or not (self.core.accepted - self.core.over or self.seen['parts']):
            self.silent, self.pause = None, 1.0
            return False
        self.silent = now if self.silent is None else self.silent
        if now - self.silent <= self.pause:
            return False
        self.silent, self.pause = now, min(2 * self.pause, 30.0)
        return True

    def hopeless(self, now):
        """Three new subscriptions have not helped, although Nav2 is up. Then only a new process does, which introduces itself to Nav2 again. Not later: the
        controller of Nav2 ends its part after 10 s without progress, and then there is nothing left to see it by."""
        return self.silent is not None and self.pause >= 8 and now - self.silent > 2 and self.core.up(now, self.seen)

    # ---- one tick

    def look(self, now):
        goal, w = self.watch[self.goal], self.watch
        server = goal.now if goal.many is None or now - goal.many <= 30 else None  # a dead one is gone by then: two navigations at work
        if server != self.server:
            self.server, self.server_since = server, now
        silent = now - self.server_since <= SETTLE_S and any(x.active is None for x in w.values())
        parts = set().union(*(w[a].ids() for a in self.c['actions']['parts']))
        others = set().union(*(w[a].ids() for a in self.c['actions']['others']))
        self.fix = self.place.fix(now)
        self.lost = self.locator.look(now, self.fix)
        self.seen = {'server': server, 'ready': self.ready, 'active': None if silent else goal.ids() | others, 'parts': None if silent else parts,
                     'ended': set(goal.ended), 'estop': self.estop if self.c['topics']['estop'] else False,
                     'took': self.took if now - self.took_at <= INPUT_S else None, 'link': self.link, 'lost': self.lost,
                     'pose_at': self.fix.at if self.fix else None, 'pose': self.fix.pose[:2] if self.fix else (None, None),
                     'speed': self.place.speed, 'travelled': self.place.travelled}
        self.core.look(now, self.seen)

    def why_not(self, now):
        """Why the AI could not go anywhere now, or None."""
        if self.core.active(now, self.seen) or self.seen['parts'] or not self.core.settled():
            return 'busy'
        return self.files.error or self.exactly(self.core.wrong(now, self.seen, Goal('', now, self.seen['travelled'], self.seen['server'])))

    def exactly(self, why):
        return 'the limiter does not answer' if why == 'a person has control' and self.seen['took'] is None else why

    def ask(self, now, raw):
        """A request of the AI."""
        try:
            what, name, to = request(raw, self.c['map']['places'])
            if what == 'stop':
                if self.job:
                    self.end('stopped', 'the AI asked for it')
                self.core.goal = None  # its id stays on disk: tick() takes the lease away and cancels it
            if what == 'status':
                self.changed = True
            if what != 'navigate' or name in self.files.requests:
                return
            need(self.job is None and self.budget.open is None, 'busy')
            need(not self.files.error, self.files.error)
            x, y, _ = self.c['map']['places'][to]
            need(self.fix, 'no position')
            need(math.dist((x, y), self.fix.pose[:2]) <= self.c['goal']['distance'], 'too far for one goal')
            goal_id = uuid.uuid4().hex
            why = self.why_not(now)
            need(not why, why)
            self.budget.charge(now, self.c['goal']['distance'], self.c['goal']['seconds'])
            why = self.core.start(now, goal_id, self.seen)
            if not why:
                self.files.requests[:] = [*self.files.requests, name][-REMEMBER:]
                saved = self.files.save_goals(now, self.wall(), self.budget)
            if why:
                self.budget.settle(now, 0.0, 0.0)
                raise Refuse(why)
            self.job = {'id': name, 'to': to, 'goal': goal_id, 'at': now, 'travelled': self.seen['travelled'], 'lease': None, 'saved': saved, 'sent': False}
            self.tell(goal={'id': name, 'to': to, 'state': 'going', 'why': None})
        except Refuse as e:
            self.refuse(now, raw, str(e))

    def refuse(self, now, raw, why):
        """The log gets one line per second and reason, however many requests come."""
        last, more = self.refused.get(why, (-math.inf, 0))
        if now - last < 1:
            self.refused[why] = last, more + 1
            return
        if len(self.refused) > 50:
            self.refused.clear()
        self.refused[why] = now, 0
        try:
            name = parse(raw).get('id')
        except Refuse:
            name = None
        name = name if type(name) is str and len(name) <= 64 else None
        self.tell(refused={'id': name, 'why': why}, more=more)

    def tell(self, more=0, **what):
        self.told.update(what)
        self.changed = True
        self.files.log(self.wall(), **what, **({'more': more} if more else {}))

    def end(self, state, why):
        """The goal of the AI is over, or the core does not stand behind it any more."""
        job, self.job = self.job, None
        if not job['sent']:
            self.core.over.add(job['goal'])
        self.budget.settle(self.now, self.place.travelled - job['travelled'], self.now - job['at'])
        self.files.save_goals(self.now, self.wall(), self.budget)
        self.tell(goal={'id': job['id'], 'to': job['to'], 'state': state, 'why': why})

    def arrived(self, job):
        x, y, _ = self.c['map']['places'][job['to']]
        return self.lost is None and self.fix and math.dist((x, y), self.fix.pose[:2]) <= 0.5

    def tick(self, now, requests=()):
        self.now, known = now, len(self.core.disk)
        self.look(now)
        for raw in requests:
            self.ask(now, raw)
        lease, stray, why = self.core.tick(now, self.seen)
        self.out.lease(lease)
        why = self.exactly(why)
        if self.job and self.core.goal is None:
            code = self.watch[self.goal].ended.get(self.job['goal'])
            if why:
                self.end('stopped', why)
            elif code == 4 and self.arrived(self.job):
                self.end('arrived', None)
            else:
                self.end('failed', {4: 'the navigation says that it has arrived, but the robot is somewhere else', 5: 'somebody cancelled it',
                                    6: 'the navigation gave up'}.get(code, 'the navigation did not take it'))
        if self.job and not self.job['sent'] and self.files.error:
            self.core.goal = None
            self.end('failed', self.files.error)
        if self.job and not self.job['sent']:
            # The limiter must have this lease first, otherwise the speeds could still count as a person's. It answers after it has
            # read, but the first answer can be to a moment before.
            self.job['lease'] = self.job['lease'] or lease.made
            if sum(at > self.job['lease'] for at in self.answers) >= 2 and self.files.on_disk('goals.json', self.job['saved']):
                self.job['sent'] = self.out.goal(self.job['goal'], self.c['map']['places'][self.job['to']])
        for goal_id in stray:
            if now - self.asked.get(goal_id, -math.inf) >= ASK_S:
                action = next((a for a, w in self.watch.items() if goal_id in w.ids()), self.goal)
                if self.out.cancel(action, goal_id):
                    self.asked[goal_id] = now
        self.asked = {i: t for i, t in self.asked.items() if now - t < KEEP_S}
        if self.core.restart(now, self.seen):
            allowed = due(self.restarts, now) if self.c['restart'] else None  # only for what it says: the other side counts for itself
            self.restarts = allowed or self.restarts
            self.hint = 'restarted from outside' if allowed else 'the navigation does not come back; a person has to restart it'
            self.files.log(self.wall(), navigation=self.hint)
            if self.c['restart']:
                self.out.restart()
        elif self.core.up(now, self.seen):
            self.hint = None
        if why != self.why:
            self.why, self.changed = why, True
            self.files.log(self.wall(), lease=why or 'ok', longest_gap=round(self.longest, 3))
        if len(self.core.disk) != known or now - self.saved >= 1 and self.files.errors:  # perhaps there is room again
            self.files.save_goals(now, self.wall(), self.budget)
        if now - self.saved >= 1 or self.files.saved != self.files.marks():
            self.files.save_position(self.place.odometry, self.place.corrected)
            self.saved = now
        return lease

    # ---- what others may know

    def status(self):
        """For the AI."""
        why = self.why_not(self.now)
        return {'ready': why is None, 'why': why, **self.told, 'places': sorted(self.c['map']['places']),
                'position': [round(v, 2) for v in self.fix.pose] if self.fix and self.lost is None else None}

    def details(self):
        """For a person."""
        return {**self.status(), 'lock': self.files.position.get('lock'), 'lost': self.lost, 'map': self.place.map,
                'seen_position': [round(v, 3) for v in self.fix.pose] if self.fix else None, 'navigation': 'up' if self.core.up(self.now, self.seen) else self.hint or 'not up',
                'goals_of_the_ai': len(set(self.core.disk) - self.core.over), 'goals_of_others': len((self.seen['active'] or set()) - set(self.core.disk)),
                'parts': len(self.seen['parts'] or ()), 'person_has_control': self.seen['took'], 'errors': self.files.errors, 'longest_gap': round(self.longest, 3), 'travelled': round(self.place.travelled, 2), 'without_correction': round(self.place.blind, 2)}

    def confirm(self, pose):
        """A person has compared `pose`, which "status" had shown, with where the robot really is. Returns why not, or None."""
        if not self.fix:
            return 'there is no position'
        if not (type(pose) is list and len(pose) == 3 and all(map(number, pose)) and math.dist(pose[:2], self.fix.pose[:2]) <= 0.2
                and abs(math.remainder(pose[2] - self.fix.pose[2], math.tau)) <= 0.2):
            return 'the position is not the one that was confirmed; look again'
        if not self.locator.confirm(self.fix):
            return self.locator.bad(self.fix, person=True) or 'the map is not the one in the settings'
        self.lost, self.changed = None, True
        self.files.log(self.wall(), confirmed=pose)


# ---------------------------------------------------------------- sockets


class Link:
    """The connection to the limiter."""

    def __init__(self, path, turn_radius):
        self.path, self.radius, self.connection, self.way = path, turn_radius, None, None
        self.sees, self.limiter_sees = [], []  # how many senders: I for the limiter's inputs, the limiter for mine

    def drop(self, nav):
        if self.connection:
            self.connection.close()
        self.connection = self.way = None
        self.limiter_sees = []
        nav.on_limiter_gone()

    def read(self, now, nav):
        if not self.connection:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            s.setblocking(False)
            try:
                s.connect(self.path)
                self.connection = s
            except OSError:
                s.close()
            return
        for _ in range(100):
            try:
                data = self.connection.recv(1000)
                m = json.loads(data)
                made, took, way, sees = m['at'] / 1e9, m['took'], m['metres'] + self.radius * m['radians'], m['sees']
                if type(sees) is not list or not all(type(n) is int for n in sees):
                    raise ValueError
            except BlockingIOError:
                return
            except (OSError, ValueError, LookupError, TypeError):
                return self.drop(nav)
            nav.on_limiter(now, made, took)
            nav.place.sent += max(0.0, way - self.way) if self.way is not None else 0.0  # a new limiter counts from 0
            self.way, self.limiter_sees = way, sees

    def lease(self, lease, nav):
        if self.connection:
            try:
                self.connection.send(json.dumps({'made': int(lease.made * 1e9), 'valid': lease.valid, 'clear': lease.clear, 'other': lease.other,
                                                 'sees': self.sees}).encode())
            except OSError:  # also when it does not read; then it is not worth more than none
                self.drop(nav)


class Alive:
    """The entrance says here twice a second that its main loop runs. The kernel says who it is."""

    def __init__(self, path, uid):
        if os.path.lexists(path):
            os.unlink(path)  # of the process before
        self.uid, self.socket = uid, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        self.socket.bind(path)
        os.chmod(path, 0o666)
        self.socket.setblocking(False)

    def heard(self):
        heard = False
        for _ in range(100):
            try:
                _, extra, _, _ = self.socket.recvmsg(16, socket.CMSG_SPACE(12))
            except BlockingIOError:
                break
            heard |= any(kind == socket.SCM_CREDENTIALS and struct.unpack('3i', data)[1] == self.uid for _, kind, data in extra)
        return heard


# ---------------------------------------------------------------- program


class Ros:
    """Everything that needs ROS. Nobody spins the node: read() takes the messages itself. What arrives has arrived after the read
    before, so that is the time it gets: too old rather than too new."""

    def __init__(self, c):
        import rclpy
        from action_msgs.msg import GoalStatusArray
        from action_msgs.srv import CancelGoal
        from geometry_msgs.msg import PoseWithCovarianceStamped
        from nav2_msgs.action import NavigateToPose
        from nav_msgs.msg import OccupancyGrid, Odometry
        from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
        from sensor_msgs.msg import LaserScan
        from std_msgs.msg import Bool, String
        from std_srvs.srv import Trigger
        from tf2_msgs.msg import TFMessage
        rclpy.init(args=['x', '--ros-args', '--log-level', 'fatal', '--disable-rosout-logs', '--disable-external-lib-logs'],
                   signal_handler_options=rclpy.signals.SignalHandlerOptions.NO)
        self.node, self.c, self.nav, t = rclpy.create_node('ai_gate_core', start_parameter_services=False), c, None, c['topics']
        self.String, self.Status, self.Goal, self.Cancel, self.Ready = String, GoalStatusArray, NavigateToPose.Impl.SendGoalService, CancelGoal, Trigger
        newest = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
        self.sure = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.requests = self.listen(String, t['request'], QoSProfile(depth=50))
        self.odom, self.scan = self.listen(Odometry, t['odom'], newest), self.listen(LaserScan, t['scan'], newest)
        self.tf = self.listen(TFMessage, t['tf'], QoSProfile(depth=100, reliability=ReliabilityPolicy.BEST_EFFORT))
        self.corrected, self.map = self.listen(PoseWithCovarianceStamped, t['corrected'], self.sure), self.listen(OccupancyGrid, t['map'], self.sure)
        self.estop = self.listen(Bool, t['estop'], newest) if t['estop'] else None
        self.estop_at = -math.inf
        self.status = self.node.create_publisher(String, t['status'], self.sure)
        self.statuses = {}                                     # action -> subscription
        self.actions = [c['actions']['goal'], *c['actions']['parts'], *c['actions']['others']]
        self.goal = self.node.create_client(self.Goal, c['actions']['goal'] + '/_action/send_goal')
        self.cancels = {a: self.node.create_client(CancelGoal, a + '/_action/cancel_goal') for a in self.actions[:1 + len(c['actions']['parts'])]}
        self.ready = self.node.create_client(Trigger, c['ready'])
        self.open, self.asked_ready = {}, -math.inf            # questions without an answer: (what, number) -> (when, id)

    def listen(self, kind, topic, qos):
        return self.node.create_subscription(kind, topic, lambda _: None, qos)

    @staticmethod
    def take(sub, raw=False):
        with sub.handle:
            got = sub.handle.take_message(sub.msg_type, raw)
        return got[0] if got else None

    def publishers(self, topic):
        return {bytes(i.endpoint_gid).hex() for i in self.node.get_publishers_info_by_topic(topic)}

    def matched(self, action):
        """Only for the log, so whatever goes wrong here must not end this process."""
        try:
            from rclpy.impl.implementation_singleton import rclpy_implementation as rclpy
            with self.statuses[action].handle:
                event = rclpy.EventHandle(self.statuses[action].handle, rclpy.rcl_subscription_event_type_t.RCL_SUBSCRIPTION_MATCHED)
                with event:
                    return event.take_event().current_count
        except Exception:
            return None

    def send(self, what, client, question, now, about=None):
        if not client.service_is_ready():
            return False
        with client.handle:
            number = client.handle.send_request(question)
        self.open[what, number] = now, about
        while len(self.open) > 200:
            del self.open[next(iter(self.open))]
        return True

    def answers(self, what, client, kind):
        for _ in range(50):
            with client.handle:
                header, answer = client.handle.take_response(kind.Response)
            if header is None:
                return
            if asked := self.open.pop((what, header.request_id.sequence_number), None):
                yield *asked, answer

    def read(self, now, before):
        """Everything that has arrived. Returns the requests of the AI."""
        nav, frames = self.nav, self.c['frames']
        nav.place.on_publishers(self.publishers(self.c['topics']['odom']))
        again = nav.goals if nav.unheard(now) else []
        if again:  # visible publishers, and how many of them the subscription is connected to: 0 = not connected, otherwise the data do not arrive
            nav.files.log(nav.wall(), subscribed_again={a: [len(self.publishers(a + '/_action/status')), self.matched(a)] for a in again})
        for a in self.actions:
            topic, w = a + '/_action/status', nav.watch[a]
            if w.look(now, self.publishers(topic)) or a in again and w.now:
                if a in self.statuses:
                    self.node.destroy_subscription(self.statuses[a])
                self.statuses[a] = self.listen(self.Status, topic, self.sure)
            while w.now and (m := self.take(self.statuses[a])):
                w.on_status([(bytes(s.goal_info.goal_id.uuid).hex(), s.status) for s in m.status_list])
        if m := self.take(self.odom):
            p, v = m.pose.pose, m.twist.twist.linear
            nav.place.on_odom(before, (p.position.x, p.position.y, heading(p.orientation)), math.hypot(v.x, v.y))
        for _ in range(200):
            m = self.take(self.tf)
            if not m:
                break
            for t in m.transforms:
                if t.child_frame_id.lstrip('/') == frames['odom'] and t.header.frame_id.lstrip('/') == frames['map']:
                    p = t.transform.translation
                    nav.place.on_shift(before, (p.x, p.y, heading(t.transform.rotation)))
        if self.take(self.scan, True):
            nav.place.on_scan(before)
        nav.place.on_correctors(self.publishers(self.c['topics']['corrected']))
        if m := self.take(self.corrected):
            nav.place.on_corrected([m.header.stamp.sec, m.header.stamp.nanosec])
        if m := self.take(self.map):
            nav.place.map = map_id(m)
        if self.estop:
            if m := self.take(self.estop):
                nav.estop, self.estop_at = m.data, before
            elif now - self.estop_at > 1:
                nav.estop = None
        for _, goal_id, answer in self.answers('goal', self.goal, self.Goal):
            nav.on_goal_answer(goal_id, answer.accepted)
        for a, client in self.cancels.items():
            for asked, goal_id, answer in self.answers(a, client, self.Cancel):
                nav.on_cancel_answer(asked, goal_id, answer.return_code)
        for asked, _, answer in self.answers('ready', self.ready, self.Ready):
            nav.on_ready(asked, answer.success)
        if now - self.asked_ready >= 1 and self.send('ready', self.ready, self.Ready.Request(), now):
            self.asked_ready = now
        found = []
        for _ in range(50):
            m = self.take(self.requests)
            if not m:
                break
            found.append(m.data)
        return found

    def send_goal(self, now, goal_id, place):
        """Every field comes from the settings. The time 0 means: the newest position."""
        q = self.Goal.Request()
        q.goal_id.uuid = list(bytes.fromhex(goal_id))
        p = q.goal.pose
        p.header.frame_id = self.c['frames']['map']
        p.pose.position.x, p.pose.position.y = map(float, place[:2])
        p.pose.orientation.z, p.pose.orientation.w = math.sin(place[2] / 2), math.cos(place[2] / 2)
        return self.send('goal', self.goal, q, now, goal_id)

    def send_cancel(self, now, action, goal_id):
        q = self.Cancel.Request()
        q.goal_info.goal_id.uuid = list(bytes.fromhex(goal_id))
        return any(q.goal_info.goal_id.uuid) and self.send(action, self.cancels[action], q, now, goal_id)


def heading(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def map_id(m):
    """The content counts, not the name: the frame is called "map" whatever is in it."""
    i, o = m.info, m.info.origin
    head = (i.resolution, i.width, i.height, o.position.x, o.position.y, o.position.z, o.orientation.x, o.orientation.y, o.orientation.z, o.orientation.w)
    return hashlib.sha256(repr(head).encode() + bytes(m.data)).hexdigest()[:16]


class Out:
    """What the Navigator sends."""

    def __init__(self, ros, link, trigger):
        self.ros, self.link, self.trigger, self.now = ros, link, trigger, None

    def lease(self, lease):
        self.link.lease(lease, self.ros.nav)

    def goal(self, goal_id, place):
        return self.ros.send_goal(self.now, goal_id, place)

    def cancel(self, action, goal_id):
        return self.ros.send_cancel(self.now, action, goal_id)

    def restart(self):
        """A unit of root watches this file. It only learns that it is time; which unit it restarts is written in its own settings."""
        try:
            Path(self.trigger).write_text(f'{time.time():.3f}\n')
        except OSError as e:
            say(f'cannot ask for a restart of the navigation: {e}')


def write_all(files):
    try:
        while True:
            files.work()
    except BaseException:  # like the main loop
        say(traceback.format_exc())
        os._exit(1)


def main(path):
    os.set_blocking(1, False)
    c = json.loads(Path(path).read_text())
    settings(c)
    run, now = Path(c['run']), time.monotonic()
    files = Files(c['state'], now, time.time(), boot())
    ros, link = Ros(c), Link(c['limiter'], c['robot']['turn_radius'])
    out = Out(ros, link, run / 'restart-navigation')
    nav = ros.nav = Navigator(c, files, out, now)
    alive = Alive(str(run / 'entrance.sock'), c['entrance'])
    handed = run / 'well.json'  # only from one process to the next
    if handed.exists():
        well = handed.read_text()
        handed.unlink()  # first, so that bad content stops only one start
        nav.core.go_on(now, json.loads(well))

    def ends_itself(why):
        handed.write_text(json.dumps(nav.core.well))
        raise RuntimeError(why)

    def answer(m):
        why = None
        if m.get('do') == 'position-ok':
            why = nav.confirm(m.get('pose'))
        elif m.get('do') != 'status':
            why = 'unknown command'
        return {'ok': why is None, 'error': why, 'pid': os.getpid(), **nav.details()}
    control = Control(socket.socket(fileno=3), answer)  # see sd_listen_fds(3)

    names = [(t / 'comm').read_text().strip() for t in Path('/proc/self/task').iterdir()]
    if sum(n.startswith('dds.udp.') for n in names) < 3 or not any(n.startswith('dds.ev') for n in names):
        raise RuntimeError(f'this DDS library has other threads than the ones that Ears can watch: {names}')
    ears, told, said = Ears(), 0.0, 0.0
    apart, mine = Apart(now), hears(c)
    still_here(b'WATCHDOG_USEC=5000000')  # the start may take longer than that, the rest may not
    threading.Thread(target=write_all, args=(files,), daemon=True).start()
    ending = []
    signal.signal(signal.SIGTERM, lambda *_: ending.append(True))
    due = before = time.monotonic()
    while not ending:
        now = out.now = time.monotonic()
        nav.longest = max(nav.longest, now - before)
        link.read(before, nav)
        if alive.heard():
            nav.link = before
        requests = ros.read(now, before)
        nav.tick(now, requests)
        before = now
        control.serve(now)
        if nav.changed or now - said >= 1:
            ros.status.publish(ros.String(data=json.dumps(nav.status())))
            nav.changed, said = False, now
        if hangs := ears.deaf(now):
            raise RuntimeError(f'the thread {hangs} of the DDS library hangs')
        if now - told >= 1:
            still_here()
            told = now
            here, link.sees = senders(ros.node, mine), senders(ros.node, c['hears'])
            if apart.missing(now, here, link.limiter_sees, nav.place.sent):
                fewer = {n: [a, b] for n, a, b in zip(mine, here, link.limiter_sees) if a < b}
                ends_itself(f'does not see all that the limiter sees: {fewer} senders')
            if nav.hopeless(now) and now - apart.started > NEW_S and now - apart.moved > STILL_S:
                ends_itself('does not see the goal that Nav2 works on, after three new subscriptions')
        wait = due + CORE_S - time.monotonic()
        due += CORE_S - min(wait, 0)  # after a delay the rhythm starts again; no burst to catch up
        time.sleep(max(wait, 0))


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except BaseException:  # not one step further in a state that nobody has thought of. The limiter sees the socket close and stops the robot
        say(traceback.format_exc())
        os._exit(1)  # right here: afterwards Python would take the node apart, and a library that hangs would hold that up
    os._exit(0)
