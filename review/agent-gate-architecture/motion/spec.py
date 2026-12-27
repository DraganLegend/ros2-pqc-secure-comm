"""Executable specification of supervision and of the limiter (DESIGN.md section 7). A design artefact, NOT product code: no ROS,
no sockets, no threads. The caller passes in the time; everything is on one CLOCK_MONOTONIC, which all processes of one host share.

Locator is the position good enough to let the agent move? Compares the raw localisation with wheels and IMU.
Core    decides every CORE_S whether the agent's goal is still the one it stands behind and inside its limits. Yes = new lease.
Limiter is the last process before the base driver and the only one that it listens to. An installation has one of two modes:
        navigate: the agent names a place, the core sends the goal. Without a fresh lease the limiter sends zeros.
        velocity: the agent sends speeds through mcm-agent-interlock. No core and no lease; a silent interlock means zero.
"""
import math
from typing import NamedTuple

# The one table of times (DESIGN.md 3.4 has the same numbers). Seconds.
CORE_S = 0.10        # period of the core
LIMITER_S = 0.05     # period of the limiter
GAP_S = 0.15         # longest gap between two outputs that is still normal; after a longer one the limiter drops all it knows
LEASE_S = 0.50       # life of a lease
INPUT_S = 0.30       # life of a speed, a teleop message and a "way is free"; also the pause that separates two goals
LINK_S = 2.0         # the entrance may be gone this long
SETTLE_S = 5.0       # an unanswered goal can still start for this long; a new navigation server has this long to report its goals
PART_S = 2.0         # this long after the agent's last goal and its last part: until then nobody else's navigation
CANCEL_S = 0.5       # a part that is left over is cancelled only after this long: a person's new goal may have taken it over
KEEP_S = 600.0       # ids of goals that are over are forgotten after this long
SWITCH_S = 5.0       # after this long with somebody else's goal and none of the agent's, the speeds are no longer left over from the agent's
READY_S = 5.0        # "all of the navigation stack is up" counts for this long; the core asks every second
RESTART_S = 45.0     # blocked for this long: restart the navigation stack from outside. It came back by itself after 24 s at the latest
AFTER_S = 0.5        # speeds of somebody else's goal may still come for this long after its end; 0.36 measured


class Lease(NamedTuple):
    made: float          # when the core made it, not when it arrived: a lease that waited in a buffer is an old lease
    valid: bool          # False = stop now
    clear: bool          # no goal of the agent is active, and none can still become active
    other: bool = False  # somebody else's goal is active: the only thing that makes speeds that are not the agent's pass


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


# ---- the last process before the base

class Limiter:
    """`took`: a person took the robot away from the agent, with the teleop device or with `ai-gate block`; only a person gives it
    back. True at the start, because this process cannot know whether one had it when it went down.
    `ended`: the speeds that the agent's last goal left behind have ended. `free`: the speeds that come now are somebody else's."""

    def __init__(self, v, w, navigate=True, idle_zeros=False, veto=False):
        self.v, self.w, self.navigate, self.idle_zeros, self.veto = v, w, navigate, idle_zeros, veto
        self.took, self.lease, self.auto, self.agent, self.person, self.cycle = True, None, None, None, None, None
        self.free, self.ended, self.moved, self.stray = False, False, None, None
        self.other, self.theirs, self.way = None, None, None

    def on_lease(self, now, lease, from_core):
        """`from_core`: the peer of the Unix socket has the user id of the core."""
        if from_core and lease.made <= now and (not self.lease or lease.made >= self.lease.made):
            if not lease.clear:
                self.free, self.ended, self.moved = False, False, now
            self.other = (now if self.other is None else self.other) if lease.other else None  # since when
            self.theirs = now if lease.other else self.theirs  # the last time
            self.lease = lease

    def on_core_gone(self):
        """The socket was closed. The next core has to say everything again."""
        self.lease, self.other, self.theirs, self.free, self.ended, self.moved = None, None, None, False, False, None

    def on_autonomy(self, now, v, w):
        """The robot's own navigation. Whose goal it follows, only the core knows."""
        self.release(now)
        if not (v or w) or not (self.auto and now - self.auto[0] <= INPUT_S):
            self.stray = None
        if not self.free and (v or w):
            self.stray = now if self.stray is None else self.stray
            if now - self.stray > INPUT_S:  # not just the first speeds of a goal of a person that the core has not reported yet
                self.ended = False
            if not self.ended:
                self.moved = now
        self.auto = (now, v, w)

    def release(self, now):
        """A speed counts as somebody else's only while the core sees somebody else's goal. Speeds that nobody stands behind are
        zeros, however late they come: after a goal of the agent follow_path can begin whenever the host has time again.
        And after a goal of the agent Nav2 still sends speeds, because velocity_smoother slows down. So its speeds must have ended
        first (INPUT_S of zeros or silence), or somebody else's goal must have been active for SWITCH_S."""
        self.moved = now if self.moved is None else self.moved
        theirs = self.theirs is not None and now - self.theirs <= AFTER_S
        if self.fresh(now) and self.lease.clear:
            self.ended = self.ended or now - self.moved > INPUT_S or self.other is not None and now - self.other > SWITCH_S
            self.free = self.ended and theirs

    def on_agent(self, now, v, w):
        """Mode "velocity": what mcm-agent-interlock lets through."""
        self.agent = (now, v, w)

    def on_teleop(self, now, v, w):
        """Normally the device is silent unless the person holds the enabling switch, so every message counts, zero too.
        `idle_zeros`: a device that always sends; then only a speed counts, and letting go of the stick is a zero at once."""
        if self.idle_zeros and not v and not w:
            self.person = None
        else:
            self.took, self.person = True, (now, v, w)

    def on_way(self, now, free):
        """Optional input "way is free", for a later obstacle detector. Used only with `veto`, and then it has to keep coming."""
        self.way = (now, free)

    def fresh(self, now):
        return bool(self.lease and self.lease.valid and now - self.lease.made <= LEASE_S)

    def hand_back(self, now):
        """`ai-gate resume`: a person says so, at the robot or at the operator station; never the agent."""
        ready = not self.navigate or self.fresh(now) and self.lease.clear
        if ready and not (self.person and now - self.person[0] <= INPUT_S):
            self.took, self.auto, self.agent = False, None, None
        return not self.took

    def source(self, now):
        """The first in this order that is alive and may drive: person, robot's own navigation, agent. (speed, caused by the agent)"""
        def alive(x):
            return x and 0 <= now - x[0] <= INPUT_S
        if alive(self.person):
            return self.person, False
        if alive(self.auto) and not self.navigate:
            return self.auto, False
        if alive(self.auto) and self.fresh(now) and (self.free if self.lease.clear else not self.took):
            return self.auto, not self.lease.clear
        if alive(self.agent) and not self.navigate and not self.took:
            return self.agent, True
        return None, True

    def output(self, now):
        """Every LIMITER_S, also without any input: (v, w) for the base driver."""
        if self.cycle is not None and now - self.cycle > GAP_S + 1e-9:
            self.on_core_gone()  # this process was stopped; all it knows is old, and it may have missed a goal of the agent
            self.person = self.auto = self.agent = self.way = None
        self.cycle = now
        self.release(now)
        source, limited = self.source(now)
        if source is None or not finite(*source[1:]):
            return 0.0, 0.0
        _, v, w = source
        if not limited:  # what a person asks for is not the gate's business
            return v, w
        if self.veto and not (self.way and self.way[1] is True and 0 <= now - self.way[0] <= INPUT_S):
            return 0.0, 0.0
        scale = min(1.0, self.v / abs(v) if v else 1.0, self.w / abs(w) if w else 1.0)  # one factor: the curve stays the same
        return v * scale, w * scale
