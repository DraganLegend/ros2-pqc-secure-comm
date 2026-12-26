"""Executable specification of supervision and of the limiter (DESIGN.md section 7). A design artefact, NOT product code: no ROS,
no sockets, no threads. The caller passes in the time; everything is on one CLOCK_MONOTONIC, which all processes of one host share.

Core    decides every CORE_S whether the agent's goal is still the one it stands behind and inside its limits. Yes = new lease.
Limiter is the last process before the base driver and the only one that it listens to. An installation has one of two modes:
        navigate: the agent names a place, the core sends the goal. Without a fresh lease the limiter sends zeros.
        velocity: the agent sends speeds through mcm-agent-interlock. No core and no lease; a silent interlock means zero.
"""
import math
from typing import NamedTuple

CORE_S, LIMITER_S, LEASE_S, INPUT_S = 0.10, 0.05, 0.50, 0.30  # periods; life of a lease; life of a velocity or teleop message
LINK_S = 2.0         # the entrance may be gone this long
SETTLE_S = 5.0       # a goal without any answer from the navigation stack for this long will not be accepted any more


class Lease(NamedTuple):
    made: float      # when the core made it, not when it arrived: a lease that waited in a buffer is an old lease
    valid: bool      # False = stop now
    clear: bool      # no goal of the agent is active, and none can still become active


class Limits(NamedTuple):
    v: float         # m/s, m/s^2, m, s
    w: float
    brake: float
    driver: float    # the base driver stops by itself when it has heard nothing for this long; math.inf = never
    pose_age: float  # oldest pose that still counts
    seconds: float
    distance: float


def reaction(limits) -> float:
    """How far the robot can go after it crossed a line, in the worst order of events: the pose is as old as allowed, the core
    looks one period later, dies before it can say stop, the limiter dies just before the lease runs out, the base driver
    notices that, the base brakes. A driver without a timeout makes this infinite, and then nothing ever starts."""
    late = limits.pose_age + CORE_S + LEASE_S + LIMITER_S + limits.driver
    return limits.v * late + limits.v ** 2 / (2 * limits.brake)


def finite(*values) -> bool:
    return all(type(v) in (int, float) and math.isfinite(v) for v in values)


class Goal(NamedTuple):
    id: str
    started: float
    travelled: float  # odometer at the start


class Core:
    """`disk` is a list that survives a crash; every id is in it before the goal is sent."""

    def __init__(self, limits, inside, disk):
        self.limits, self.inside, self.disk, self.goal = limits, inside, disk, None
        self.sent, self.first = {}, None  # when each goal was sent, and when this process looked for the first time

    def start(self, now, goal_id, seen):
        """None = send the goal, but only after the lease of the tick that follows has gone to the limiter: until then the
        limiter still believes that the agent has no goal. Otherwise the reason why not."""
        goal = Goal(goal_id, now, seen['travelled'])
        why = 'busy' if self.goal or seen['active'] or not self.settled(now, seen) else self.wrong(now, seen, goal)  # as for a running goal
        if not why:
            self.disk.append(goal_id)
            self.goal, self.sent[goal_id] = goal, now
        return why

    def settled(self, now, seen):
        """No goal of ours can still start: each one has ended or was refused, or nobody has answered for SETTLE_S."""
        self.first = now if self.first is None else self.first
        return all(i in seen['ended'] or now - self.sent.get(i, self.first) > SETTLE_S for i in self.disk)

    def wrong(self, now, seen, goal):
        """The first reason to stop, or None. Written so that a missing value or NaN is a reason."""
        if seen['estop'] is not False:
            return 'E-stop'
        if seen['active'] is None:
            return 'the navigation stack has not said which goals are active'
        ours = seen['active'] & set(self.disk)
        if ours - ({goal.id} if goal else set()):
            return 'a goal of ours that nobody stands behind'
        if not goal:
            return None  # somebody else's goal, or none: not the agent's motion
        if seen['took'] is not False:
            return 'a person has control'
        if not (finite(seen['link']) and now - seen['link'] <= LINK_S):
            return 'entrance is gone'
        if not (finite(seen['pose_at'], *seen['pose']) and 0 <= now - seen['pose_at'] <= self.limits.pose_age):
            return 'pose is too old'
        if not self.inside(*seen['pose'], reaction(self.limits)):
            return 'too close to the edge of the area'
        if not (finite(seen['speed']) and abs(seen['speed']) <= self.limits.v * 1.1):
            return 'too fast'
        if not now - goal.started <= self.limits.seconds:
            return 'took too long'
        if not seen['travelled'] - goal.travelled <= self.limits.distance:
            return 'went too far'
        return None

    def tick(self, now, seen):
        """Every CORE_S, in the same loop that takes the decisions. Returns (lease, ids to cancel, reason)."""
        if self.goal and self.goal.id in seen['ended']:
            self.goal = None
        why = self.wrong(now, seen, self.goal)
        if why:
            self.goal = None  # it stays on disk, so it is refused until the navigation stack says that it has ended
        ours = (seen['active'] or set()) & set(self.disk)
        stray = ours - ({self.goal.id} if self.goal else set())
        clear = not why and not self.goal and not ours and self.settled(now, seen)
        return Lease(now, clear or bool(self.goal) and not stray, clear), stray, why


class Limiter:
    """`took`: a person took the robot away from the agent, with the teleop device or with `ai-gate estop`; only a person gives it
    back. True at the start, because this process cannot know whether one had it when it went down."""

    def __init__(self, v, w, navigate=True):
        self.v, self.w, self.navigate = v, w, navigate
        self.took, self.lease, self.auto, self.agent, self.person, self.cycle = True, None, None, None, None, None

    def on_lease(self, now, lease, from_core):
        """`from_core`: the peer of the Unix socket has the user id of the core."""
        if from_core and lease.made <= now and (not self.lease or lease.made >= self.lease.made):
            if lease.clear and not (self.lease and self.lease.clear):
                self.auto = None  # the last speed of the agent's goal is not the first one of the person's
            self.lease = lease

    def on_autonomy(self, now, v, w):
        """The robot's own navigation. Whose goal it follows, only the core knows."""
        self.auto = (now, v, w)

    def on_agent(self, now, v, w):
        """Mode "velocity": what mcm-agent-interlock lets through."""
        self.agent = (now, v, w)

    def on_teleop(self, now, v, w):
        """Only while the person holds the enabling switch."""
        self.took, self.person = True, (now, v, w)

    def fresh(self, now):
        return bool(self.lease and self.lease.valid and now - self.lease.made <= LEASE_S)

    def hand_back(self, now):
        """A person says so, at the robot or at the operator station; never the agent."""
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
        # A person who has taken over still may use the robot's own navigation, once no goal of the agent is left.
        if alive(self.auto) and (not self.navigate or self.fresh(now) and (self.lease.clear or not self.took)):
            return self.auto, self.navigate and not self.lease.clear
        if alive(self.agent) and not self.navigate and not self.took:
            return self.agent, True
        return None, True

    def output(self, now):
        """Every LIMITER_S, also without any input: (v, w) for the base driver."""
        if self.cycle is not None and now - self.cycle > 2 * LIMITER_S:
            self.lease = self.person = self.auto = self.agent = None  # this process was stopped; all it knows is old
        self.cycle = now
        source, limited = self.source(now)
        if source is None or not finite(*source[1:]):
            return 0.0, 0.0
        _, v, w = source
        if not limited:  # what a person asks for is not the gate's business
            return v, w
        scale = min(1.0, self.v / abs(v) if v else 1.0, self.w / abs(w) if w else 1.0)  # one factor: the curve stays the same
        return v * scale, w * scale
