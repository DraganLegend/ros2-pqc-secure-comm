"""Executable specification of supervision and of the limiter (DESIGN.md section 7). A design artefact, NOT product code: no ROS,
no sockets, no threads. The caller passes in the time; everything is on one CLOCK_MONOTONIC, which all processes of one host share.

Core    decides every CORE_S whether the agent's goal is still the one it stands behind and inside its limits. Yes = new lease.
Limiter is the last process before the base driver. Without a fresh lease it sends zeros.
"""
import math
from typing import NamedTuple

CORE_S, LIMITER_S, LEASE_S, INPUT_S = 0.10, 0.05, 0.50, 0.30  # periods; life of a lease; life of a velocity or teleop message
LINK_S = 2.0         # the agent may be silent this long


class Lease(NamedTuple):
    made: float      # when the core made it, not when it arrived: a lease that waited in a buffer is an old lease
    valid: bool      # False = stop now
    clear: bool      # no goal of the agent is active any more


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

    def start(self, now, goal_id, seen):
        """None = send the goal now; otherwise the reason why not."""
        goal = Goal(goal_id, now, seen['travelled'])
        why = 'busy' if self.goal or seen['active'] else self.wrong(now, seen, goal)  # with every check that a running goal gets
        if not why:
            self.disk.append(goal_id)
            self.goal = goal
        return why

    def wrong(self, now, seen, goal):
        """The first reason to stop, or None. Written so that a missing value or NaN is a reason."""
        if seen['estop'] is not False:
            return 'E-stop'
        ours = seen['active'] & set(self.disk)
        if ours - ({goal.id} if goal else set()):
            return 'a goal of ours that nobody stands behind'
        if not goal:
            return None  # somebody else's goal, or none: not the agent's motion
        if seen['took'] is not False:
            return 'a person has control'
        if not (finite(seen['link']) and now - seen['link'] <= LINK_S):
            return 'agent is gone'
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
        stray = seen['active'] & set(self.disk) - ({self.goal.id} if self.goal else set())
        clear = not self.goal and not seen['active'] & set(self.disk)
        return Lease(now, not why and not stray, clear), stray, why


class Limiter:
    """Starts as if a person had control, because it cannot know whether one had it when it went down."""

    def __init__(self, v, w):
        self.v, self.w = v, w
        self.took, self.lease, self.auto, self.person, self.cycle = True, None, None, None, None

    def on_lease(self, now, lease, from_core):
        """`from_core`: the peer of the Unix socket has the user id of the core."""
        if from_core and finite(lease.made) and lease.made <= now and (not self.lease or lease.made >= self.lease.made):
            self.lease = lease

    def on_autonomy(self, now, v, w):
        self.auto = (now, v, w)

    def on_teleop(self, now, v, w):
        """Only while the person holds the enabling switch."""
        self.took, self.person = True, (now, v, w)

    def fresh(self, now):
        return bool(self.lease and self.lease.valid and now - self.lease.made <= LEASE_S)

    def hand_back(self, now):
        """A person says so, at the robot or at the operator station; never the agent."""
        if self.fresh(now) and self.lease.clear and not (self.person and now - self.person[0] <= INPUT_S):
            self.took, self.auto = False, None
        return not self.took

    def output(self, now):
        """Every LIMITER_S, also without any input: (v, w) for the base driver."""
        if self.cycle is not None and now - self.cycle > 2 * LIMITER_S:
            self.auto = None  # this process was stopped; what waited in the queues is old
        self.cycle = now
        source = self.person if self.person and now - self.person[0] <= INPUT_S else None
        if source is None and not self.took and self.fresh(now):
            source = self.auto
        if source is None or not now - source[0] <= INPUT_S or not finite(*source[1:]):
            return 0.0, 0.0
        _, v, w = source
        scale = min(1.0, self.v / abs(v) if v else 1.0, self.w / abs(w) if w else 1.0)  # one factor: the curve stays the same
        return v * scale, w * scale
