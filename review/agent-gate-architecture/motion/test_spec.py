"""Single rules first, then a robot in a room with a navigation stack that misbehaves and processes that die at random times."""
import math
import random

import pytest

import spec
from spec import (AFTER_S, CORE_S, ENDED, GAP_S, INPUT_S, LEASE_S, LIMITER_S, READY_S, REJECTED, RESTART_S, PART_S, SETTLE_S, SWITCH_S, UNKNOWN, ACCEPTED, Core, Fix, Lease,
                  Limiter, Limits, Locator, TRUST, Trust, reaction)

LIMITS = Limits(v=0.3, w=1.0, brake=0.5, driver=0.5, pose_age=0.5, seconds=60.0, distance=15.0, error=0.4)
ROOM = 10.0
NAN = float('nan')


def inside(x, y, gap):
    return gap < x < ROOM - gap and gap < y < ROOM - gap


def seen(**change):
    """`ready` is always fine here, except in the tests of it."""
    return {**dict(server='nav', ready=math.inf, lost=None, parts=set(), estop=False, took=False, active=set(), ended=set(), link=0.0, pose=(5.0, 5.0), pose_at=0.0, speed=0.0, travelled=0.0), **change}


def driving(now=0.0):
    """A limiter that passes the motion of a goal of the agent at `now`."""
    lim = Limiter(0.3, 1.0)
    lim.on_lease(now, Lease(now, True, True), True)
    assert lim.hand_back(now)
    lim.on_lease(now, Lease(now, True, False), True)
    lim.output(now)
    lim.on_autonomy(now, 0.2, 0.1)
    return lim


# ---- limiter

def test_passes_with_a_lease():
    assert driving().output(0.05) == (0.2, 0.1)


@pytest.mark.parametrize('v,w', [(5.0, 0.0), (-5.0, 0.0), (0.3, 9.0), (1.0, 1.0), (1e308, 1e308)])
def test_speed_limit_keeps_the_curve(v, w):
    lim = driving()
    lim.on_autonomy(0.0, v, w)
    a, b = lim.output(0.05)
    assert abs(a) <= 0.3 + 1e-9 and abs(b) <= 1.0 + 1e-9 and a * v >= 0 and abs(a * w - b * v) <= 1e-9 * abs(v * w)


@pytest.mark.parametrize('v,w', [(NAN, 0.0), (0.1, math.inf), (None, 0.0)])
def test_bad_number_is_zero_and_not_the_last_speed(v, w):
    lim = driving()
    lim.on_autonomy(0.0, v, w)
    assert lim.output(0.05) == (0.0, 0.0)


def run(lim, start, end, each=lambda t: None):
    """Outputs of all cycles in (start, end]."""
    out, n = [], round((end - start) / LIMITER_S)
    for i in range(1, n + 1):
        t = start + i * LIMITER_S
        each(t)
        out.append((t, lim.output(t)))
    return out


def test_core_dies_then_zero_is_sent_again_and_again():
    lim = driving()
    out = run(lim, 0.0, 2.0, lambda t: lim.on_autonomy(t, 0.2, 0.0))
    assert all(v == 0.2 for t, (v, _) in out if t <= LEASE_S - 1e-9)
    assert all(o == (0.0, 0.0) for t, o in out if t > LEASE_S + 1e-9) and len(out) == 40


def test_core_says_stop_then_zero_in_the_next_cycle():
    lim = driving()
    lim.on_lease(0.04, Lease(0.04, False, False), True)
    assert lim.output(0.05) == (0.0, 0.0)


def test_navigation_stack_goes_silent():
    lim = driving()
    out = run(lim, 0.0, 1.0, lambda t: lim.on_lease(t, Lease(t, True, False), True))
    assert out[0][1] != (0.0, 0.0) and all(o == (0.0, 0.0) for t, o in out if t > INPUT_S + 1e-9)


@pytest.mark.parametrize('lease,from_core,why', [
    (Lease(1.0, True, True, True), False, 'another process of the robot writes to the socket'),
    (Lease(0.0, True, True, True), True, 'the lease waited in the buffer'),
    (Lease(99.0, True, True, True), True, 'a lease from the future would live longer'),
    (Lease(NAN, True, True, True), True, 'NaN'),
], ids=lambda v: v if isinstance(v, str) else '')
def test_lease_that_does_not_count(lease, from_core, why):
    lim = driving()
    run(lim, 0.0, 0.95)
    lim.on_lease(1.0, lease, from_core)
    lim.on_autonomy(1.0, 0.2, 0.0)
    assert lim.output(1.0) == (0.0, 0.0), why


def test_old_lease_does_not_undo_a_stop():
    lim = driving()
    assert lim.output(0.05) != (0.0, 0.0)
    lim.on_lease(0.1, Lease(0.08, False, False), True)
    lim.on_lease(0.1, Lease(0.02, True, False), True)
    assert lim.output(0.1) == (0.0, 0.0)


def test_stopped_and_continued_limiter_drops_old_speeds():
    lim = driving()
    lim.output(0.05)
    lim.on_autonomy(5.0, 0.2, 0.0)  # was in the queue since 0.05, is read now
    lim.on_lease(5.0, Lease(5.0, True, False), True)
    assert lim.output(5.0) == (0.0, 0.0)


@pytest.mark.parametrize('say', [lambda lim: lim.on_agent(5.0, 0.2, 0.0), lambda lim: lim.on_teleop(5.0, 0.2, 0.0)])
def test_stopped_and_continued_limiter_in_velocity_mode(say):
    lim = velocity_mode()
    say(lim)
    assert lim.output(5.0) == (0.0, 0.0)


def test_person_wins_at_once_and_the_agent_does_not_come_back_by_itself():
    lim = driving()
    lim.on_teleop(0.05, -0.1, 0.0)
    assert lim.output(0.05) == (-0.1, 0.0)

    def busy(t):
        lim.on_autonomy(t, 0.2, 0.0)
        lim.on_lease(t, Lease(t, True, False), True)
    out = run(lim, 0.05, 5.0, busy)
    assert all(o == (0.0, 0.0) for t, o in out if t > 0.05 + INPUT_S + 1e-9)


def test_person_drives_without_core_and_without_lease():
    lim = Limiter(0.3, 1.0)
    lim.on_teleop(1.0, 0.1, 0.0)
    assert lim.output(1.0) == (0.1, 0.0)


@pytest.mark.parametrize('lease,person,ok,why', [
    (Lease(1.0, True, True), None, True, 'normal'),
    (Lease(1.0, True, False), None, False, 'the old goal of the agent has not ended'),
    (Lease(0.4, True, True), None, False, 'no fresh word from the core'),
    (Lease(1.0, False, True), None, False, 'the core says stop'),
    (Lease(1.0, True, True), 0.9, False, 'the person still holds the switch'),
    (None, None, False, 'no core'),
], ids=lambda v: v if isinstance(v, str) else '')
def test_hand_back(lease, person, ok, why):
    lim = Limiter(0.3, 1.0)
    if person:
        lim.on_teleop(person, 0.0, 0.0)
    if lease:
        lim.on_lease(1.0, lease, True)
    assert lim.hand_back(1.0) is ok, why


def test_speed_from_before_the_hand_back_is_forgotten():
    lim = Limiter(0.3, 1.0)
    lim.on_autonomy(0.95, 0.2, 0.0)
    lim.on_lease(1.0, Lease(1.0, True, True), True)
    assert lim.hand_back(1.0) and lim.output(1.0) == (0.0, 0.0)


def test_limiter_starts_blocked():
    lim = Limiter(0.3, 1.0)
    lim.on_lease(0.0, Lease(0.0, True, False), True)
    lim.on_autonomy(0.0, 0.2, 0.0)
    assert lim.output(0.0) == (0.0, 0.0)


def person_first(lim, until, lease=Lease(0.0, True, True, True)):
    """The core says at every cycle: no goal of the agent, but one of a person. Nothing drives. Returns the time."""
    for i in range(1, round(until / LIMITER_S) + 1):
        lim.on_lease(i * LIMITER_S, lease._replace(made=i * LIMITER_S), True)
        lim.output(i * LIMITER_S)
    return i * LIMITER_S


@pytest.mark.parametrize('lease,moves,why', [
    (Lease(1.0, True, True, True), True, 'no goal of the agent is left, and the person has sent the robot somewhere'),
    (Lease(1.0, True, False), False, 'the speed may come from the goal of the agent'),
    (Lease(1.0, False, False), False, 'the core says stop'),
    (None, False, 'the core is dead, nobody knows whose goal it is'),
], ids=lambda v: v if isinstance(v, str) else '')
def test_navigation_of_the_person_after_teleop(lease, moves, why):
    lim = Limiter(0.3, 1.0)
    lim.on_teleop(0.0, 0.1, 0.0)
    person_first(lim, 1.0)
    now = 1.0 if lease else 1.05 + LEASE_S
    if lease:
        lim.on_lease(now, lease, True)
    else:
        lim.cycle = now  # the limiter itself has run all the time
    lim.on_autonomy(now, 1.2, 0.0)
    assert lim.output(now) == ((1.2, 0.0) if moves else (0.0, 0.0)) and lim.took, why  # and not limited to 0.3


def tail(lim, seconds, lease, start=0.0, speed=0.4):
    """After the end of the agent's goal Nav2 still sends speeds for `seconds`, then nothing. Returns all outputs from then on."""
    def each(t):
        lim.on_lease(t, lease._replace(made=t), True)
        if t <= start + seconds + 1e-9:
            lim.on_autonomy(t, speed * (1 - (t - start) / (seconds + 0.1)), 0.0)
    return run(lim, start, start + seconds + 1.0, each)


@pytest.mark.parametrize('took', [True, False])
@pytest.mark.parametrize('seconds', [0.0, 0.2, 0.8, 4.3], ids=['at once', 'default deceleration', 'slow deceleration', 'bt_navigator crashed'])
def test_speeds_after_the_end_of_the_agents_goal_do_not_pass(seconds, took):
    lim = driving()
    lim.took = took
    out = tail(lim, seconds, Lease(0.0, True, True))
    assert all(o == (0.0, 0.0) for _, o in out), 'velocity_smoother slows down after the goal has ended; these are not the speeds of the person'
    lim.on_autonomy(out[-1][0], 1.2, 0.0)
    assert lim.output(out[-1][0]) == (0.0, 0.0), 'nobody has a goal'
    now = out[-1][0] + LIMITER_S
    lim.on_lease(now, Lease(now, True, True, True), True)
    lim.on_autonomy(now, 1.2, 0.0)
    assert lim.output(now) == (1.2, 0.0), 'after the pause it is the person'


def test_zeros_end_the_tail_as_well_as_silence():
    lim = driving()
    run(lim, 0.0, 0.4, lambda t: (lim.on_lease(t, Lease(t, True, True, True), True), lim.on_autonomy(t, 0.0, 0.0)))
    lim.on_autonomy(0.4, 0.2, 0.0)
    assert lim.output(0.4) == (0.2, 0.0)


def test_goal_of_the_person_that_replaces_the_agents_without_a_pause():
    lim = driving()
    each = lambda t: (lim.on_lease(t, Lease(t, True, True, True), True), lim.on_autonomy(t, 0.2, 0.0))
    out = run(lim, 0.0, 7.0, each)
    assert all(o == (0.0, 0.0) for t, o in out if t < SWITCH_S) and all(o == (0.2, 0.0) for t, o in out if t > SWITCH_S + 0.15)


@pytest.mark.parametrize('took', [True, False])
def test_speeds_that_nobody_stands_behind(took):
    """follow_path of the agent's old goal may begin at any time later, when the host has time again. The core cannot tell before it sees it."""
    lim = driving()
    lim.took = took
    run(lim, 0.0, 60.0, lambda t: lim.on_lease(t, Lease(t, True, True), True))
    out = run(lim, 60.0, 70.0, lambda t: (lim.on_lease(t, Lease(t, True, True), True), lim.on_autonomy(t, 0.2, 0.0)))
    assert {o for _, o in out} == {(0.0, 0.0)}


def test_goal_of_a_person_does_not_wait_because_its_first_speed_came_before_its_status():
    """The real Nav2 sent the first speed 22 ms after it had accepted a goal; the core looks every 100 ms."""
    lim = Limiter(0.3, 1.0)
    run(lim, 0.0, 9.0, lambda t: lim.on_lease(t, Lease(t, True, True), True))
    out = run(lim, 9.0, 12.0, lambda t: (lim.on_lease(t, Lease(t, True, True, t > 9.22), True), lim.on_autonomy(t, 1.2, 0.0)))
    assert all(o == ((1.2, 0.0) if t > 9.22 else (0.0, 0.0)) for t, o in out)


@pytest.mark.parametrize('between', [None, 0.0], ids=['silence', 'zeros'])
def test_next_goal_of_a_person_does_not_wait_either(between):
    lim = Limiter(0.3, 1.0)
    run(lim, 0.0, 1.0, lambda t: lim.on_lease(t, Lease(t, True, True), True))
    speed = lambda t: 1.2 if t < 2.0 or t > 5.0 else between
    each = lambda t: (lim.on_lease(t, Lease(t, True, True, 1.12 < t < 2.0 or t > 5.12), True), speed(t) is None or lim.on_autonomy(t, speed(t), 0.0))
    out = run(lim, 1.0, 6.0, each)
    assert all(o == (1.2, 0.0) for t, o in out if 1.2 < t < 1.9 or t > 5.2) and all(o == (0.0, 0.0) for t, o in out if 2.4 < t < 5.1)


def test_goal_of_a_person_waits_when_stray_speeds_came_before_it():
    """Those may be a late path of the agent, and Nav2 goes on with that for a second when the person's goal comes."""
    lim = Limiter(0.3, 1.0)
    run(lim, 0.0, 9.0, lambda t: lim.on_lease(t, Lease(t, True, True), True))
    out = run(lim, 9.0, 16.0, lambda t: (lim.on_lease(t, Lease(t, True, True, t > 9.52), True), lim.on_autonomy(t, 1.2, 0.0)))
    assert all(o == (0.0, 0.0) for t, o in out if t < 14.5) and all(o == (1.2, 0.0) for t, o in out if t > 14.7)


def test_speeds_of_a_person_end_soon_after_their_goal():
    lim = Limiter(0.3, 1.0)
    person_first(lim, 1.0)
    out = run(lim, 1.0, 3.0, lambda t: (lim.on_lease(t, Lease(t, True, True, t <= 2.0), True), lim.on_autonomy(t, 1.2, 0.0)))
    assert all(o == ((1.2, 0.0) if t <= 2.0 + AFTER_S else (0.0, 0.0)) for t, o in out if abs(t - 2.0 - AFTER_S) > 0.01)


def test_waiting_for_the_pause_begins_again_with_every_goal_of_the_agent_and_every_core():
    for event in (lambda lim, t: lim.on_lease(t, Lease(t, True, False), True), lambda lim, t: lim.on_core_gone()):
        lim = driving()
        run(lim, 0.0, 1.0, lambda t: lim.on_lease(t, Lease(t, True, True, True), True))
        assert lim.free
        event(lim, 1.0)
        assert not lim.free
        lim.on_lease(1.05, Lease(1.05, True, True, True), True)
        lim.on_autonomy(1.05, 0.2, 0.0)
        assert lim.output(1.05) == (0.0, 0.0)


def test_lost_connection_is_a_stop_in_the_next_cycle():
    lim = driving()
    lim.on_core_gone()
    assert lim.output(0.05) == (0.0, 0.0)


@pytest.mark.parametrize('period', [0.05, 0.09, 0.11, 0.12, GAP_S])
def test_every_allowed_period_of_the_limiter_works_for_the_person(period):
    lim = Limiter(0.3, 1.0)
    for i in range(1, 100):
        lim.on_teleop(i * period - 0.01, 0.2, 0.0)
        assert lim.output(i * period) == (0.2, 0.0)


def test_worst_time_to_zero_after_the_core_dies():
    """DESIGN.md 3.4: LEASE_S + GAP_S, for every allowed period and phase."""
    worst = 0.0
    for period in (0.05, 0.1, GAP_S):
        for k in range(30):
            lim = driving()
            t = lim.cycle = -k * period / 30
            while t < 0 or lim.output(t) != (0.0, 0.0):
                t += period
                lim.on_autonomy(t, 0.2, 0.0)
            worst = max(worst, t)
    assert LEASE_S < worst <= LEASE_S + GAP_S + 1e-9


def test_reaction_uses_the_worst_allowed_gap():
    assert reaction(LIMITS) == pytest.approx(0.3 * (0.5 + 0.1 + 0.5 + GAP_S + 0.5) + 0.3 ** 2 / (2 * 0.5))


# ---- what counts as "a person has control"

def test_zero_from_a_device_with_an_enabling_switch_counts():
    lim = driving()
    lim.on_teleop(0.05, 0.0, 0.0)
    assert lim.output(0.05) == (0.0, 0.0) and lim.took


def test_device_that_always_sends():
    lim = Limiter(0.3, 1.0, idle_zeros=True)
    lim.on_teleop(0.0, 0.0, 0.0)
    lim.on_lease(0.0, Lease(0.0, True, True), True)
    assert lim.hand_back(0.0), 'an idle device must not keep the robot'
    lim.on_teleop(0.05, 0.0, 0.0)
    assert not lim.took
    lim.on_teleop(0.05, 0.1, 0.0)
    assert lim.took and lim.output(0.05) == (0.1, 0.0) and not lim.hand_back(0.1)
    lim.on_teleop(0.1, 0.0, 0.0)
    assert lim.output(0.1) == (0.0, 0.0) and lim.took
    lim.on_teleop(0.15, NAN, 0.0)
    assert lim.output(0.15) == (0.0, 0.0) and lim.person


# ---- optional input "way is free"

@pytest.mark.parametrize('way,moves', [(None, False), ((0.0, True), True), ((0.0, False), False), ((0.0, None), False), ((-0.3, True), False)])
def test_way_is_free(way, moves):
    lims = driving(), velocity_mode()
    for lim in lims:
        lim.veto = True
        if way:
            lim.on_way(*way)
        assert (lim.output(0.05) != (0.0, 0.0)) is moves
        lim.on_teleop(0.05, 0.1, 0.0)
        assert lim.output(0.1) == (0.1, 0.0), 'never in the way of a person'


def velocity_mode(now=0.0):
    lim = Limiter(0.3, 1.0, navigate=False)
    assert lim.hand_back(now)
    lim.output(now)
    lim.on_agent(now, 0.2, 0.0)
    return lim


def test_velocity_mode():
    lim = velocity_mode()
    out = run(lim, 0.0, 1.0)  # the interlock hangs; the base has no timeout of its own
    assert out[0][1] == (0.2, 0.0) and all(o == (0.0, 0.0) for t, o in out if t > INPUT_S + 1e-9)


@pytest.mark.parametrize('do,want,why', [
    (lambda lim: lim.on_teleop(0.05, -0.1, 0.0), (-0.1, 0.0), 'person first'),
    (lambda lim: lim.on_autonomy(0.05, 0.1, 0.0), (0.1, 0.0), 'then the navigation of the robot'),
    (lambda lim: lim.on_agent(0.05, 5.0, 0.0), (0.3, 0.0), 'speed limit, whatever the interlock lets through'),
    (lambda lim: setattr(lim, 'took', True), (0.0, 0.0), 'ai-gate block'),
], ids=lambda v: v if isinstance(v, str) else '')
def test_velocity_mode_order(do, want, why):
    lim = velocity_mode()
    do(lim)
    assert lim.output(0.05) == want, why


def test_velocity_mode_person_keeps_control():
    lim = velocity_mode()
    lim.on_teleop(0.05, 0.1, 0.0)
    out = run(lim, 0.05, 3.0, lambda t: lim.on_agent(t, 0.2, 0.0))
    assert all(o == (0.0, 0.0) for t, o in out if t > 0.05 + INPUT_S + 1e-9)
    assert lim.hand_back(3.0) and lim.output(3.05) == (0.0, 0.0)  # what the agent said before does not count
    lim.on_agent(3.1, 0.2, 0.0)
    assert lim.output(3.1) == (0.2, 0.0)


def test_navigate_mode_has_no_speeds_from_the_agent():
    lim = driving()
    lim.auto = None
    lim.on_agent(0.0, 0.2, 0.0)
    assert lim.output(0.05) == (0.0, 0.0)


# ---- core

def test_id_is_on_disk_before_the_goal_is_sent():
    disk = []
    core = Core(LIMITS, inside, disk)
    assert core.start(0.0, 'g1', seen()) is None and disk == ['g1']


@pytest.mark.parametrize('change,why', [
    (dict(took=True), 'person'), (dict(took=None), 'person'), (dict(active={'operator'}), 'busy'), (dict(estop=None), 'E-stop'),
    (dict(active=None), 'has not said'), (dict(server=None), 'has not said'), (dict(ready=None), 'not up'), (dict(lost='x'), 'x')])
def test_no_start(change, why):
    core = Core(LIMITS, inside, [])
    assert why in core.start(0.0, 'g1', seen(**change)) and core.disk == [] and core.goal is None


@pytest.mark.parametrize('change,why', [
    (dict(), None),
    (dict(took=True), 'person'),
    (dict(estop=True), 'E-stop'),
    (dict(link=-1.1), 'entrance is gone'),
    (dict(link=NAN), 'entrance is gone'),
    (dict(pose_at=0.4), 'pose is too old'),
    (dict(pose_at=1.5), 'pose is too old'),
    (dict(pose=(NAN, 5.0)), 'pose is too old'),
    (dict(pose=(0.4, 5.0)), 'edge'),
    (dict(speed=0.34), 'too fast'),
    (dict(speed=-0.34), 'too fast'),
    (dict(speed=NAN), 'too fast'),
    (dict(travelled=15.1), 'too far'),
    (dict(travelled=NAN), 'too far'),
    (dict(active={'g0', 'g1'}), 'nobody stands behind'),
    (dict(server=None), 'has not said'),
    (dict(server='nav again', active=None), 'has not said'),
    (dict(server='nav again', active=set()), 'was restarted'),
    (dict(ready=None), 'not up'),
    (dict(ready=NAN), 'not up'),
    (dict(ready=1.0 - READY_S - 0.1), 'not up'),
    (dict(lost='position does not agree'), 'does not agree'),
    (dict(pose=(1.2, 5.0)), None),
    (dict(pose=(1.0, 5.0)), 'edge'),
])
def test_every_tick_looks_at_everything(change, why):
    core = Core(LIMITS, inside, ['g0'])
    assert core.start(0.0, 'g1', seen(ended={'g0'})) is None
    lease, cancel, got = core.tick(1.0, seen(**{**dict(active={'g1'}, link=1.0, pose_at=1.0), **change}))
    if why is None:
        assert lease == Lease(1.0, True, False) and not cancel and got is None
    else:
        assert why in got and not lease.valid and not lease.clear and 'g1' in cancel


def test_driver_without_timeout_never_starts():
    assert 'edge' in Core(LIMITS._replace(driver=math.inf), inside, []).start(0.0, 'g1', seen())


def test_no_start_close_to_the_edge():
    """Otherwise a chain of goals that are stopped at once creeps out of the area; the random runs below found that."""
    assert 'edge' in Core(LIMITS, inside, []).start(0.0, 'g1', seen(pose=(0.5, 5.0)))


def test_too_long():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    assert core.tick(60.1, seen(active={'g1'}, link=60.0, pose_at=60.0))[2] == 'took too long'


def test_goal_without_an_answer():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    now = lambda t, **k: seen(link=t, pose_at=t, **k)
    assert core.tick(4.9, now(4.9))[0].valid
    lease, ask, why = core.tick(5.1, now(5.1))
    assert not lease.valid and ask == {'g1'} and 'no answer' in why
    assert core.tick(5.2, now(5.2, active={'g1'}))[:2] == (Lease(5.2, False, False), {'g1'}), 'accepted after all: it is cancelled'
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(4.0, now(4.0, active={'g1'}))
    assert core.tick(5.1, now(5.1, active={'g1'}))[0].valid


def test_first_goal_after_boot():
    """Nav2 sends no status at all before its first goal. Measured with Nav2 1.3.14: nothing for 20 s, four clean starts."""
    core = Core(LIMITS, inside, [])
    now = lambda t: seen(active=None, link=t, pose_at=t)
    assert not core.tick(0.0, now(0.0))[0].valid and 'has not said' in core.start(4.9, 'g1', now(4.9))
    assert core.tick(5.1, now(5.1))[0] == Lease(5.1, True, True) and core.start(5.1, 'g1', now(5.1)) is None


def test_new_server_is_not_silent_because_the_old_one_was():
    """A status that has not arrived yet could name a goal of a person."""
    core = Core(LIMITS, inside, [])
    core.tick(0.0, seen(active=None))
    assert core.tick(6.0, seen(active=None))[0].valid
    core.tick(6.1, seen(server=None, active=None))
    assert not core.tick(6.2, seen(server='nav again', active=None))[0].valid


def test_navigation_stack_crashes_while_the_agents_goal_runs():
    """The new one sends no status either, and does not know the id. Without the question the core would wait for ever."""
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    assert core.tick(1.0, seen(active={'g1'}, link=1.0, pose_at=1.0))[0].valid
    assert not core.tick(1.1, seen(server=None, active=None, link=1.1, pose_at=1.1))[0].valid
    now = lambda t: seen(server='nav again', active=None, link=t, pose_at=t)
    lease, ask, _ = core.tick(3.0, now(3.0))
    assert not lease.valid and ask == {'g1'}
    core.answer(3.0, 'g1', UNKNOWN)
    assert not core.tick(3.1, now(3.1))[0].valid  # is a person's goal running there? 5 s without a status means no
    lease, ask, _ = core.tick(8.2, now(8.2))
    assert lease == Lease(8.2, True, True) and not ask and core.start(8.2, 'g2', now(8.2)) is None


@pytest.mark.parametrize('asked,code,over,why', [
    (0.5, UNKNOWN, False, 'the goal may still be on its way'),
    (4.9, UNKNOWN, False, 'the same'),
    (5.1, UNKNOWN, True, 'it is lost'),
    (0.5, ENDED, True, 'the server had it, and it is over'),
    (5.1, ACCEPTED, False, 'it is being cancelled, not over yet'),
    (5.1, REJECTED, False, 'it goes on'),
], ids=lambda v: v if isinstance(v, str) and ' ' in v else '')
def test_answer_of_the_cancel_service(asked, code, over, why):
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    lease, ask, _ = core.tick(0.1, seen(took=True))
    assert ask == {'g1'} and lease == Lease(0.1, False, False)  # stopped before the navigation stack accepted it
    core.answer(asked, 'g1', code)
    now = lambda t: seen(link=t, pose_at=t)
    assert core.tick(6.0, now(6.0))[0].clear is over and (core.start(6.0, 'g2', now(6.0)) is None) is over, why


def test_unknown_after_it_was_accepted_means_over():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(0.1, seen(active={'g1'}))
    core.tick(0.2, seen(took=True))
    core.answer(0.2, 'g1', UNKNOWN)
    assert core.settled() and core.tick(0.2 + PART_S + 0.1, seen())[0].clear


def test_navigation_stack_that_starts_again():
    """Before all of it is up, the real one sent up to three speeds, 0.40 rad/s. A goal of a person that is there already must not let them pass."""
    core = Core(LIMITS, inside, [])
    core.tick(0.0, seen(ready=0.0))
    assert core.tick(3.0, seen(ready=2.0))[0].valid
    new = lambda ready: seen(server='nav again', active={'operator'}, ready=ready)
    assert not core.tick(8.0, new(7.9))[0].valid, 'the question is older than this server'
    assert not core.tick(10.6, new(None))[0].valid
    assert core.tick(13.2, new(13.0))[0] == Lease(13.2, True, True, True)
    assert not core.tick(13.1 + READY_S, new(13.0))[0].valid, 'no answer any more: it hangs'


def blocked(core, start, end, **look):
    return [t for t in range(start, end) if core.tick(float(t), seen(**look)) and core.restart(float(t), seen(**look))]


def test_navigation_stack_does_not_come_back():
    """8 of 41 kills of bt_navigator: the lifecycle manager waits for an answer for ever, without a time limit."""
    core = Core(LIMITS, inside, [])
    assert blocked(core, 0, 100) == []
    first, second = blocked(core, 100, 200, server=None, active=None)
    assert RESTART_S <= first - 100 <= RESTART_S + 1 and second - first == RESTART_S + 1, 'the next one has as much time'
    assert blocked(Core(LIMITS, inside, []), 0, 50, ready=None) == [46], 'there, but not up'
    assert blocked(core, 200, 210) == [] and blocked(core, 210, 250, server=None, active=None) == [], 'it had come back'


def test_goal_that_navigation_does_not_end():
    core = Core(LIMITS, inside, ['g1'])
    assert blocked(core, 0, 50, active={'g1'}) == [46]
    assert blocked(core, 50, 200, active={'operator'}) == [], 'a person drives with it'
    core.start(200.0, 'g2', seen(ended={'g1'}, link=200.0, pose_at=200.0))
    assert blocked(core, 200, 260, active={'g2'}, ended={'g1'}, link=NAN) == [245], 'stopped, and the goal does not end'
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    for t in range(1, 60):
        core.tick(t, seen(active={'g1'}, link=t, pose_at=t))
        assert core.goal and not core.restart(t, seen(active={'g1'}, link=t, pose_at=t))


def test_part_that_goes_on_after_the_goal():
    """Seen with the real Nav2: navigate_to_pose has ended, follow_path still drives."""
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    lease, cancel, _ = core.tick(0.1, seen(active={'g1'}, parts={'path1'}, link=0.1, pose_at=0.1))
    assert lease == Lease(0.1, True, False) and not cancel  # normal
    after = lambda *parts: seen(ended={'g1'}, parts=set(parts))
    assert core.tick(0.2, after('path1'))[:2] == (Lease(0.2, False, False), set()), 'a goal of a person may come and take it over'
    assert core.tick(0.8, after('path1'))[:2] == (Lease(0.8, False, False), {'path1'}) and core.start(0.2, 'g2', after('path1')) == 'busy'
    assert core.tick(60.0, after('path1'))[0].valid is False
    assert core.tick(60.1, after())[0] == core.tick(61.9, after())[0]._replace(made=60.1) == Lease(60.1, False, False), 'its speeds have not ended yet'
    assert core.tick(62.1, after())[0].clear


def test_parts_outlive_the_server_that_started_them():
    """bt_navigator was killed. follow_path is in another process and went on for 13.4 s; the new bt_navigator was there before."""
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(0.1, seen(active={'g1'}, parts={'path1'}, link=0.1, pose_at=0.1))
    new = lambda *parts: seen(server='nav2', active={'operator'}, parts=set(parts))
    core.tick(7.5, new('path1'))
    core.answer(7.6, 'g1', UNKNOWN)
    for t in (7.7, 13.0, 13.4):
        assert core.tick(t, new('path1'))[:2] == (Lease(t, False, False, True), set())
    assert not core.tick(13.5, new())[0].clear and core.tick(15.5, new())[0].clear


def test_part_that_begins_after_the_goal():
    """The same when follow_path was asked for before the goal was cancelled, and starts later."""
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(0.1, seen(active={'g1'}))
    after = lambda *parts: seen(ended={'g1'}, parts=set(parts))
    assert core.tick(0.2, after())[0] == Lease(0.2, False, False), 'not yet: it would pass as the motion of a person'
    assert core.tick(3.0, after())[0].clear
    assert core.tick(4.0, after('path1'))[:2] == (Lease(4.0, False, False), set()), 'or it is the path of a goal of a person that is not visible yet'
    assert core.tick(4.1, {**after('path1'), 'active': {'operator'}})[1] == set()
    assert core.tick(4.6, after('path1'))[:2] == (Lease(4.6, False, False), {'path1'})


def test_parts_of_a_goal_of_a_person_are_left_alone():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(0.1, seen(active={'g1'}))
    theirs = seen(ended={'g1'}, active={'operator'}, parts={'path2'})
    assert core.tick(0.2, theirs)[1] == set() and core.tick(2.3, theirs)[:2] == (Lease(2.3, True, True, True), set())
    assert core.tick(2.4, {**theirs, 'active': set()})[1] == set(), 'known to be theirs, also when their goal has ended'
    assert core.tick(5.4, seen(ended={'g1'}, parts={'spin1'}))[:2] == (Lease(5.4, True, True), set()), 'a spin from RViz, long after our goal'
    assert core.start(5.4, 'g2', seen(ended={'g1'}, parts={'spin1'})) == 'busy'


def test_part_that_a_goal_of_a_person_took_over_is_not_cancelled():
    """The real Nav2 goes on with the same follow_path for a second. Cancelled, it ends the person's goal as "succeeded"."""
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(0.1, seen(active={'g1'}, parts={'path1'}))
    theirs = lambda *parts: seen(ended={'g1'}, active={'operator'}, took=True, parts=set(parts))
    for t in (0.2, 0.9, 60.0):
        assert core.tick(t, theirs('path1'))[:2] == (Lease(t, False, False, True), set())
    assert core.tick(60.1, theirs('path2'))[:2] == (Lease(60.1, False, False, True), set())
    assert core.tick(62.1, theirs('path2'))[:2] == (Lease(62.1, True, True, True), set())


def test_part_is_cancelled_half_a_second_after_the_goal_not_after_its_own_beginning():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(0.1, seen(active={'g1'}, parts={'path1'}))
    core.tick(9.9, seen(active={'g1'}, parts={'path1'}, link=9.9, pose_at=9.9))
    assert core.tick(10.0, seen(ended={'g1'}, parts={'path1'}))[1] == set() and core.tick(10.6, seen(ended={'g1'}, parts={'path1'}))[1] == {'path1'}


def test_ids_are_forgotten_in_the_end():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(500.0, seen(ended={'g1'}))
    assert core.disk == ['g1']
    core.tick(601.0, seen(ended={'g1'}))
    assert core.disk == []
    core = Core(LIMITS, inside, ['g1'])
    core.tick(0.0, seen())
    core.tick(9999.0, seen())
    assert core.disk == ['g1'], 'nobody has said that it is over'


def test_restarted_core_stops_a_part_without_a_goal():
    core = Core(LIMITS, inside, ['g1'])
    assert core.tick(0.0, seen(ended={'g1'}, parts={'path1'}))[0] == Lease(0.0, False, False)
    assert core.tick(0.6, seen(ended={'g1'}, parts={'path1'}))[:2] == (Lease(0.6, False, False), {'path1'})


def test_silent_parts_are_waited_for():
    core = Core(LIMITS, inside, [])
    assert not core.tick(0.0, seen(parts=None))[0].valid and 'has not said' in core.start(0.1, 'g1', seen(parts=None)) and core.tick(5.1, seen(parts=None))[0].clear


def test_no_answer_blocks_for_ever():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(0.1, seen(took=True))
    assert core.tick(500.0, seen())[:2] == (Lease(500.0, False, False), {'g1'}) and core.start(500.0, 'g2', seen()) == 'busy'


def test_goal_that_starts_after_all():
    """It was given up as lost and is active now: stop, cancel, and it is not taken for a goal of a person."""
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    core.tick(0.1, seen(took=True))
    core.answer(5.1, 'g1', UNKNOWN)
    assert core.tick(5.2, seen())[0].clear
    assert core.tick(9.0, seen(active={'g1'}))[:2] == (Lease(9.0, False, False), {'g1'})


def test_the_id_for_everybodys_goals_is_never_sent():
    core = Core(LIMITS, inside, [])
    assert 'all goals' in core.start(0.0, '0' * 32, seen()) and core.disk == [] and core.goal is None


def test_after_a_restart_only_own_goals_are_cancelled():
    core = Core(LIMITS, inside, ['g1'])
    lease, cancel, _ = core.tick(0.0, seen(active={'g1', 'operator'}))
    assert cancel == {'g1'} and not lease.valid
    assert core.tick(0.1, seen(active={'operator'}, ended={'g1'}))[1] == set()
    assert core.tick(2.2, seen(active={'operator'}, ended={'g1'}))[0] == Lease(2.2, True, True, True)


def test_next_goal_after_the_end_of_the_last():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    assert not core.tick(0.1, seen(ended={'g1'}))[1] and core.start(0.1, 'g2', seen(ended={'g1'})) is None


def test_restarted_core_asks_about_goals_that_it_does_not_know_about():
    core = Core(LIMITS, inside, ['g1'])
    assert core.tick(100.0, seen())[:2] == (Lease(100.0, False, False), {'g1'})
    core.answer(100.0, 'g1', UNKNOWN)
    assert not core.tick(104.0, seen())[0].valid  # sent just before the crash?
    core.answer(105.1, 'g1', UNKNOWN)
    assert not core.tick(105.2, seen())[1] and core.tick(107.3, seen())[0].clear


# ---- is the position good enough: a robot that drives, a localisation that goes wrong

def move(p, d, turn=0.0):
    return p[0] + d * math.cos(p[2]), p[1] + d * math.sin(p[2]), p[2] + turn


class Trip:
    """A robot of the agent, 0.3 m/s in a wide circle. `fault(trip, t)` changes what the localisation or the wheels say. A goal is
    given again whenever that is allowed, as a stubborn agent would do. `true`: where the robot is."""

    def __init__(self, fault, seconds=60.0, at=10.0, core_dies=None, person=None):
        self.true = self.pose = (0.0, 0.0, 0.0)
        self.odom, self.travelled, self.sent, self.wheels = (7.0, -3.0, 1.0), 0.0, 0.0, True  # the odometry has its own origin
        self.ok, self.map, self.slip, self.offset, self.frozen, self.corrects, self.corrected = True, 'office', 0.0, (0.0, 0.0), None, True, 0.0
        self.disk, self.reasons, self.stops, self.driven_after = {}, [], 0, 0.0
        self.locator = Locator(LIMITS, 'office', self.disk)
        assert 'confirmed' in self.locator.look(0.0, self.fix(0.0)) and self.locator.confirm(self.fix(0.0))
        moving = False
        for i in range(round(seconds / CORE_S)):
            t = i * CORE_S
            if t >= at:
                fault(self, t - at)
            if core_dies and abs(t - core_dies) < 1e-6:
                self.locator = Locator(LIMITS, 'office', self.disk)
            why = self.locator.look(t, self.fix(t))
            self.reasons.append(why)
            self.stops += moving and why is not None
            moving = why is None
            step = 0.3 * CORE_S if moving else 0.0
            self.true = move(self.true, step * (1 - self.slip), step / 5)
            if self.wheels:
                self.odom = move(self.odom, step, step / 5)
                self.travelled += step
            self.sent += step
            self.driven_after += step if t >= at else 0.0

    def fix(self, t):
        x, y, yaw = self.frozen or self.true
        self.corrected = self.travelled if self.corrects else self.corrected
        return Fix(t, self.ok, self.map, (x + self.offset[0], y + self.offset[1], yaw), self.odom, self.travelled, self.travelled - self.corrected, self.sent)

    @property
    def locked(self):
        return self.disk.get('lock')


def once(**change):
    return lambda trip, t: trip.__dict__.update(change)


def freeze(trip, t):
    trip.frozen = trip.frozen or trip.true


def test_no_fault_no_stop():
    trip = Trip(lambda trip, t: None)
    assert trip.reasons == [None] * 600 and trip.stops == 0


@pytest.mark.parametrize('name,fault,stops,lock,metres', [
    ('small jump, a correct loop closure: comes back by itself', once(offset=(0.3, 0.0)), 1, None, None),
    ('jump to a wrong place in the area: a person is needed', once(offset=(3.0, 0.0)), 1, 'somewhere else', 0.0),
    ('frozen with new time stamps', freeze, 3, 'again and again', 0.7),
    ('wheels slip, the position is right', once(slip=1.0), 3, 'again and again', 0.7),
    ('other map, same numbers', once(map='warehouse'), 1, 'map', 0.0),
    ('only repeats its last correction, which looks right', once(corrects=False), 1, 'too long', 1.1),
    ('tracking lost', once(ok=False), 1, 'too long', 0.0),
    ('source cannot say whether it is tracking', once(ok=None), 1, 'too long', 0.0),
    ('lost, but the origin is sent as a good position', lambda trip, t: setattr(trip, 'frozen', (0.0, 0.0, 0.0)), 1, 'somewhere else', 0.0),
    ('position is not a number', once(offset=(NAN, 0.0)), 1, 'too long', 0.0),
], ids=lambda v: v.split(':')[0].replace(' ', '-') if isinstance(v, str) else '')
def test_localisation_fault(name, fault, stops, lock, metres):
    trip = Trip(fault)
    assert trip.stops == stops and (trip.locked is None if lock is None else lock in trip.locked)
    assert metres is None or trip.driven_after <= metres
    assert (trip.reasons[-1] is None) is (lock is None)


@pytest.mark.parametrize('step,trips', [(0.35, 1), (0.15, 2)])
def test_small_jumps_add_up(step, trips):
    """Every one of them is small enough to come back from, and they are far enough apart. Together they are not."""
    trip = Trip(lambda trip, t: setattr(trip, 'offset', (step * (1 + t // 320), 0.0)), seconds=2000.0)
    assert trip.stops == trips + 1 and 'somewhere else' in trip.locked and trip.offset[0] > 0.4


def wheels_hang(trip, t):
    """Seen with the real AMCL and slam_toolbox: the position hangs with the wheels, and Nav2 went on for 3 m."""
    trip.wheels, trip.frozen = False, trip.frozen or trip.true


def test_wheels_that_hang():
    trip = Trip(wheels_hang)
    assert trip.stops == 1 and 'wheels' in trip.locked and trip.driven_after <= 0.3 * (0.5 + CORE_S) + 0.1 + 1e-9


def rolling(ways, trust=Trust()):
    """What Locator says when the base gets `sent` and the wheels report `rolled`, metres since the start, every 0.1 s."""
    locator, out = Locator(LIMITS, 'office', {}, trust), []
    locator.confirm(Fix(0.0, True, 'office', (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0.0, 0.0))
    for i, (sent, rolled) in enumerate(ways):
        at = (rolled, 0.0, 0.0)
        out.append(locator.look(i * 0.1, Fix(i * 0.1, True, 'office', at, at, rolled, 0.0, sent)))
    return out


def test_person_gives_the_budget_back():
    """Seen with the real AMCL: it corrects only after 0.25 m or 0.2 rad from the last place, so a robot that goes to and fro uses up the
    budget, and then it stands, so AMCL never corrects again."""
    trip = Trip(once(corrects=False))
    assert 'too long' in trip.locked and trip.fix(60.0).blind > 1.0
    locator, fix = trip.locator, trip.fix(60.0)
    on = lambda way: fix._replace(at=60.0 + way, odom=move(fix.odom, way), pose=move(fix.pose, way), travelled=fix.travelled + way, blind=fix.blind + way, sent=fix.sent + way)
    assert locator.confirm(fix) and locator.look(60.1, on(0.1)) is None
    assert locator.look(60.9, on(0.9)) is None and 'correction' in locator.look(61.1, on(1.1)), 'as far as after any other correction'
    assert not locator.confirm(fix._replace(blind=None)) and not locator.confirm(fix._replace(blind=NAN)) and not locator.confirm(None)


def test_slow_wheels_are_not_hanging_wheels():
    late = [(0.03 * i, max(0.0, 0.03 * (i - 5))) for i in range(100)]  # the base reacts after half a second
    assert rolling(late) == [None] * 100
    assert rolling([(0.03 * i, 0.03 * i * 0.3) for i in range(100)]) == [None] * 100, 'less than asked for, but it moves; blocked by its own speed limit'


def test_person_unlocks_hanging_wheels():
    locator = Locator(LIMITS, 'office', {})
    fix = lambda i: Fix(i * 0.1, True, 'office', (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0.0, 0.0, min(0.03 * i, 0.3))
    locator.confirm(fix(0))
    assert [locator.look(i * 0.1, fix(i)) for i in range(1, 30)][-1] and locator.confirm(fix(30)) and locator.look(3.1, fix(31)) is None


def test_hanging_wheels_at_a_crawl():
    out = rolling([(0.004 * i, 0.0) for i in range(100)])
    assert out[25] is None and 'wheels' in out[31], '0.04 m/s: after 0.10 m and half a second'


def test_limiter_that_starts_again_counts_from_zero():
    assert rolling([(0.03 * i, 0.03 * i) for i in range(50)] + [(0.03 * i, 1.5 + 0.03 * i) for i in range(50)]) == [None] * 100
    assert 'wheels' in rolling([(5.0, 0.0)] * 5 + [(0.03 * i, 0.0) for i in range(20)])[-1]


def test_robot_that_stands_is_not_stuck():
    assert rolling([(0.0, 0.0)] * 700 + [(0.03 * i, 0.03 * i) for i in range(20)]) == [None] * 720


@pytest.mark.parametrize('source,jump,ok', [('amcl', 0.19, True), ('amcl', 0.21, False), ('slam_toolbox', 0.09, True), ('slam_toolbox', 0.12, False)])
def test_threshold_of_each_source(source, jump, ok):
    """Without any fault AMCL was up to 0.15 m and 0.15 rad away from the wheels, slam_toolbox 0.06 m and 0.01 rad."""
    locator = Locator(LIMITS, 'office', {}, TRUST[source])
    at = lambda t, x: Fix(t, True, 'office', (x, 0.0, 0.0), (0.0, 0.0, 0.0), 0.0, 0.0)
    locator.confirm(at(0.0, 0.0))
    assert (locator.look(0.1, at(0.1, jump)) is None) == ok


@pytest.mark.parametrize('source,turn,ok', [('amcl', 0.19, True), ('amcl', 0.21, False), ('slam_toolbox', 0.14, True), ('slam_toolbox', 0.16, False)])
def test_threshold_for_the_heading(source, turn, ok):
    locator = Locator(LIMITS, 'office', {}, TRUST[source])
    at = lambda t, yaw: Fix(t, True, 'office', (0.0, 0.0, yaw), (0.0, 0.0, 0.0), 0.0, 0.0)
    locator.confirm(at(0.0, 0.0))
    assert (locator.look(0.1, at(0.1, turn)) is None) == ok


def test_small_turns_add_up():
    """The robot stands still; the position moves to and fro, the heading always the same way."""
    locator = Locator(LIMITS, 'office', {})
    fix = lambda t, n: Fix(t, True, 'office', (0.12 * (n % 2), 0.0, 0.1 * n), (0.0, 0.0, 0.0), 0.0, 0.0)
    assert locator.confirm(fix(0.0, 0))
    for n, back in (1, True), (2, False):
        why = [locator.look(1000.0 * n + i / 10, fix(1000.0 * n + i / 10, n)) for i in range(30)]
        assert why[0] and (why[-1] is None) is back


def test_jumps_there_and_back_do_not_add_up():
    trip = Trip(lambda trip, t: setattr(trip, 'offset', (0.3 * (1 - t // 320 % 2), 0.0)), seconds=2000.0)
    assert trip.stops == 7 and trip.locked is None


def test_same_position_again_is_not_steady():
    trip = Trip(once(ok=False), seconds=20.0)
    fix = trip.fix(20.0)._replace(ok=True)
    assert all(trip.locator.look(20.0 + i / 10, fix) for i in range(80))
    assert trip.locator.look(28.1, fix._replace(at=28.1)), 'two positions are not enough'


def test_heading_alone():
    def turned(trip, t):
        trip.frozen = (*trip.true[:2], trip.true[2] + 1.0)
    trip = Trip(turned)
    assert trip.stops == 1 and 'somewhere else' in trip.locked


def test_slow_drift_is_not_noticed():
    """Known hole, DESIGN.md section 9: 3 cm per metre look like wheels that are a little wrong. Only the limits on distance and
    time of one action remain."""
    trip = Trip(lambda trip, t: setattr(trip, 'offset', (0.03 * trip.driven_after, 0.0)), seconds=120.0)
    assert trip.stops == 0 and trip.offset[0] > 0.9


def test_short_loss_comes_back_after_two_steady_seconds():
    trip = Trip(lambda trip, t: setattr(trip, 'ok', t > 5.0))
    dark = [i for i, why in enumerate(trip.reasons) if why]
    assert dark == list(range(dark[0], dark[-1] + 1)) and 7.0 <= len(dark) * CORE_S <= 7.3 and trip.locked is None


@pytest.mark.parametrize('change', [dict(at=None), dict(pose=(0.0, None, 0.0)), dict(odom=(0.0, 0.0, NAN)), dict(travelled=None), dict(blind=None)])
def test_position_with_a_hole_in_it(change):
    locator = Locator(LIMITS, 'office', {})
    good = Fix(0.0, True, 'office', (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0.0, 0.0)
    assert not locator.confirm(good._replace(**change)) and locator.confirm(good)
    assert locator.look(0.1, good) is None and locator.look(0.2, good._replace(**change)) == 'no position' and locator.look(0.3, None)


def test_flickering_position_is_not_steady():
    trip = Trip(lambda trip, t: setattr(trip, 'ok', round(t / CORE_S) % 10 != 0), seconds=35.0)
    assert trip.stops == 1 and trip.reasons[-1] is not None


@pytest.mark.parametrize('when', [10.1, 11.0, 13.0, 40.0])
def test_crash_of_the_core_does_not_open_the_lock(when):
    trip = Trip(once(offset=(3.0, 0.0)), core_dies=when)
    assert 'somewhere else' in trip.locked and trip.driven_after == 0.0
    assert not trip.locator.confirm(trip.fix(99.0)._replace(map='warehouse')) and trip.locator.look(99.0, trip.fix(99.0))
    assert trip.locator.confirm(trip.fix(99.0)) and trip.locator.look(99.1, trip.fix(99.1)) is None


def test_position_jumps_while_the_core_is_down():
    trip = Trip(once(offset=(3.0, 0.0)), core_dies=10.0)
    assert 'somewhere else' in trip.locked and trip.driven_after == 0.0


def test_restarted_core_goes_on_without_a_person():
    trip = Trip(lambda trip, t: None, core_dies=10.0)
    assert trip.locked is None and trip.reasons[-1] is None and 'not trusted' in trip.reasons[100]


def test_robot_was_moved_too_far_while_lost():
    def pushed(trip, t):
        trip.ok = t > 3.0
        if t < 3.0:
            trip.true, trip.odom, trip.travelled = move(trip.true, 0.04), move(trip.odom, 0.04), trip.travelled + 0.04
    assert 'too long' in Trip(pushed).locked


def test_odometry_was_reset():
    """After a reboot of the base the travelled distance starts at zero again."""
    trip = Trip(lambda trip, t: setattr(trip, 'travelled', 0.0) if t < 0.05 else None, at=1.5)
    assert trip.locked
    locator = Locator(LIMITS, 'office', {})
    fix = lambda t, travelled: Fix(t, True, 'office', (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), travelled, 0.0)
    locator.confirm(fix(0.0, 0.5))
    assert locator.look(0.1, fix(0.1, 0.0)), 'also when no speeds have been sent'


# ---- a room, a bad navigation stack, and processes that die

def drive(seed, late=3.0):
    """One run of about 40 simulated seconds. Returns the worst things that happened."""
    rnd, dt = random.Random(seed), 0.01
    core, lim, disk = Core(LIMITS, inside, []), Limiter(LIMITS.v, LIMITS.w), []
    core.disk = disk
    x, y, th, v, w, travelled = rnd.uniform(1, 9), rnd.uniform(1, 9), rnd.uniform(-3, 3), 0.0, 0.0, 0.0
    sent, active, ended, waiting = [], None, set(), []
    core_up, core_back, lim_up, lim_back, want = True, 0.0, True, 0.0, (0.0, 0.0)
    cancel_works = rnd.random() < 0.7
    age, poses, n = rnd.choice([0.0, 0.2, 0.45]), [], 0
    person_until, held, blocked_since = -1.0, (0.0, 0.0), None
    server, server_back, reported, tail, ghost, booted, ready = 'nav0', 0.0, False, None, None, 0.0, 0.0
    questions, pause, part, parts, taken = [], -1.0, None, set(), None
    worst = dict(out_of_room=0.0, over_speed=0.0, unattended=0.0, stolen=0.0, started=0, person_navigates=0.0, tails=0, spoiled=0)
    attended, moving, heard, free_until, follows = 0.0, 0.0, 0.0, -1.0, ''
    t_core = t_lim = 0.0
    for i in range(4000):
        t = i * dt
        poses.append((t, x, y))
        # --- things that go wrong
        if core_up and rnd.random() < 0.0008:
            core_up, core_back = False, t + rnd.uniform(0.2, 4)
            core.goal = None if rnd.random() < 0.7 else core.goal  # killed, or only stopped for a while
        if not core_up and t >= core_back:
            if core.goal is None:
                core = Core(LIMITS, inside, disk)
            core_up = True
        if lim_up and rnd.random() < 0.0003:
            lim_up, lim_back, lim_dead = False, t + rnd.uniform(0.2, 2), rnd.random() < 0.5
        if not lim_up and t >= lim_back:
            lim = Limiter(LIMITS.v, LIMITS.w) if lim_dead else lim
            lim_up = True
        if rnd.random() < 0.0005:
            person_until, held = t + rnd.uniform(0.1, 2), (rnd.uniform(-0.2, 0.2), rnd.uniform(-1, 1))
        # --- navigation stack: accepts late, drives anywhere, too fast, cancels late or never, crashes. Its speeds go on for a
        # while after the end of a goal (velocity_smoother; or a controller whose bt_navigator is gone), and after a new goal has
        # replaced the old one. It says nothing about goals before its first one.
        before = active
        if server and rnd.random() < 0.0003:
            # Only bt_navigator is gone. For others it is still there for up to 20 s, with the goals that it had. Whatever its goal had
            # begun goes on: mostly until everything is reset, sometimes to the end. Now and then nothing starts it again.
            ghost = server, active, ended, t + 20.0
            if active:
                part = active, t, t + (13.4 if rnd.random() < 0.2 else rnd.uniform(2.7, 5.6)), 'path-' + active
            server, server_back, active, ended, reported, sent = None, t + (99.0 if rnd.random() < 0.15 else rnd.uniform(0.5, 9.4)), None, set(), False, []
        if not server and t >= server_back:
            server, ghost, booted = f'nav{i}', None, t + rnd.uniform(0.0, 5.0)
        if server and t >= booted and i % 100 == 0:
            ready = t  # asked every second; no answer while it is down or starts
        for item in [s for s in sent if s[0] <= t]:
            sent.remove(item)
            if not server or t < booted:
                continue
            ended |= {active} if active else set()
            active = item[1]
        for item in [c for c in waiting if c[0] <= t]:
            waiting.remove(item)
            if active == item[1]:
                ended.add(active)
                active = None
        if active and rnd.random() < 0.0003:
            ended.add(active)
            active = None
        if server and t >= booted and rnd.random() < 0.0005:  # the person sends the robot somewhere, for example from RViz
            ended |= {active} if active else set()
            active = f'person{i}'
        reported = reported or bool(active)
        if before and active != before:
            tail = (before, t + rnd.choice([0.0, 0.2, 0.8])) if server else tail
        if rnd.random() < 0.002:
            pause = t + 0.5  # it looks for a new way
        if before and active != before and server and rnd.random() < 0.3:  # its follow_path goes on, or begins only now: when the host has time again
            begin = t + rnd.choice([0.0, 0.0, 0.4, 1.0, 3.0, 8.0])
            part = (before, begin, begin + rnd.uniform(4.9, 14.6), f'part{i}')
        if part and (t > part[2] or active):
            tail = (part[0], t + rnd.choice([0.0, 0.2, 0.4])) if t >= part[1] else tail
            part = None  # done, or replaced by the path of the next goal
        parts = {part[3]} if part and t >= part[1] else set()
        if active and active.startswith('g'):
            parts = {'path-' + active}
        elif before and active and before.startswith('g'):
            taken = 'path-' + before, t + 1.0  # a goal of a person goes on with the path of the agent's for a second
        if taken and active and active.startswith('person') and t <= taken[1]:
            parts = {taken[0]}
        drives = part[0] if part and t >= part[1] + 0.1 else tail[0] if tail and t <= tail[1] else active
        if i % 5 == 0 and drives and (t > pause or drives != active):  # assumed: left-over speeds have no gap of INPUT_S
            nav = (rnd.choice([0.3, 0.3, 1.5]), rnd.uniform(-0.4, 0.4))
            if lim_up:
                lim.on_autonomy(t, *nav)
                follows = drives
                worst['tails'] += lim.took and drives != active and drives.startswith('g')
        # --- person
        if t < person_until and lim_up and i % 5 == 0:
            lim.on_teleop(t, *held)
        # --- core
        if core_up and t >= t_core:
            t_core = t + CORE_S
            at, px, py = poses[max(0, i - round(age / dt))]
            shown = ghost if ghost and t < ghost[3] else (server, active, ended)
            look = dict(server=shown[0], ready=ready, lost=None, parts=parts, estop=False, took=lim.took,
                        active=({shown[1]} if shown[1] else set()) if ghost and shown is ghost or reported and server else None, ended=shown[2], link=t, pose=(px, py),
                        pose_at=at, speed=v, travelled=travelled)
            if core.goal is None and rnd.random() < 0.1:
                goal = f'g{n}'
                if core.start(t, goal, look) is None:
                    n, worst['started'] = n + 1, worst['started'] + 1
                    sent.append((t + rnd.choice([0.02, 0.02, late]), goal))
            lease, cancel, _ = core.tick(t, look)
            for goal in cancel if server else ():
                if taken and goal == taken[0] and active and active.startswith('person'):
                    worst['spoiled'] += 1
                elif goal.startswith('pa'):
                    part = part and (*part[:2], min(part[2], t + rnd.uniform(0.0, 0.3)), part[3]) if cancel_works else part
                elif goal != active:
                    questions.append((t + rnd.uniform(0.0, 0.3), core, t, goal, ENDED if goal in ended else UNKNOWN))
                elif cancel_works and not any(g == goal for _, g in waiting):
                    waiting.append((t + rnd.uniform(0.02, 1.5), goal))
            if lim_up:
                lim.on_lease(t, lease, True)
            # Left-over speeds, or a goal of a person that ours is about to replace: inside the limits of our goal.
            if lease.valid and core.goal and not (active and active != core.goal.id and active.startswith('g')):
                attended = t
            if lim.took and t > person_until and rnd.random() < 0.2:
                lim.hand_back(t)
        for q in [q for q in questions if q[0] <= t]:
            questions.remove(q)
            q[1].answer(*q[2:])
        # --- limiter and base; the driver stops by itself after 0.5 s without a message
        if lim_up and t >= t_lim:
            t_lim, want, heard = t + LIMITER_S, lim.output(t), t
            teleop = lim.person and t - lim.person[0] <= INPUT_S
            by_person = teleop or follows.startswith('person')
            if want != (0.0, 0.0) and by_person:
                free_until = t
                worst['person_navigates'] += LIMITER_S * (lim.took and not teleop)
            if want == (0.0, 0.0) or by_person:
                moving = t  # the agent's motion began after this
            else:
                worst['over_speed'] = max(worst['over_speed'], abs(want[0]) - LIMITS.v)
                worst['unattended'] = max(worst['unattended'], t - max(attended, moving))
                worst['stolen'] += LIMITER_S * lim.took
        if t - heard > LIMITS.driver:
            want = (0.0, 0.0)
        step = LIMITS.brake * dt
        v = v + max(-step, min(step, want[0] - v)) if abs(want[0]) < abs(v) or want[0] * v < 0 else want[0]
        th, x, y, travelled = th + want[1] * dt, x + v * math.cos(th) * dt, y + v * math.sin(th) * dt, travelled + abs(v) * dt
        if t < max(person_until, free_until) + 2:  # where the person drives is not the gate's business
            x, y = min(max(x, 1.0), ROOM - 1.0), min(max(y, 1.0), ROOM - 1.0)
        worst['out_of_room'] = max(worst['out_of_room'], -x, -y, x - ROOM, y - ROOM)
    return worst


@pytest.mark.parametrize('part', range(4))
def test_random_failures(part):
    runs = [drive(seed) for seed in range(part * 150, part * 150 + 150)]
    assert sum(r['started'] for r in runs) > 100  # the runs did something
    assert max(r['over_speed'] for r in runs) <= 1e-9
    assert max(r['out_of_room'] for r in runs) <= 0.0
    assert max(r['unattended'] for r in runs) <= LEASE_S + 2 * LIMITER_S
    assert max(r['spoiled'] for r in runs) == 0  # goals of a person that ended because the core cancelled their path
    assert max(r['stolen'] for r in runs) <= 0.0  # motion for the agent while a person has control
    assert sum(r['person_navigates'] for r in runs) > 10  # and yet the person's own navigation works in that time
    assert sum(r['tails'] for r in runs) > 30  # speeds of an ended goal of the agent came in while a person had control
