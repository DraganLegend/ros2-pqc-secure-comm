"""Single rules first, then a robot in a room with a navigation stack that misbehaves and processes that die at random times."""
import math
import random

import pytest

import spec
from spec import CORE_S, INPUT_S, LEASE_S, LIMITER_S, SETTLE_S, Core, Lease, Limiter, Limits

LIMITS = Limits(v=0.3, w=1.0, brake=0.5, driver=0.5, pose_age=0.5, seconds=60.0, distance=15.0)
ROOM = 10.0
NAN = float('nan')


def inside(x, y, gap):
    return gap < x < ROOM - gap and gap < y < ROOM - gap


def seen(**change):
    return {**dict(estop=False, took=False, active=set(), ended=set(), link=0.0, pose=(5.0, 5.0), pose_at=0.0, speed=0.0, travelled=0.0), **change}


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
    (Lease(1.0, True, True), False, 'another process of the robot writes to the socket'),
    (Lease(0.0, True, True), True, 'the lease waited in the buffer'),
    (Lease(99.0, True, True), True, 'a lease from the future would live longer'),
    (Lease(NAN, True, True), True, 'NaN'),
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


@pytest.mark.parametrize('lease,moves,why', [
    (Lease(1.0, True, True), True, 'no goal of the agent is left: the person may send the robot somewhere'),
    (Lease(1.0, True, False), False, 'the speed may come from the goal of the agent'),
    (Lease(0.4, True, True), False, 'the core is dead, nobody knows whose goal it is'),
], ids=lambda v: v if isinstance(v, str) else '')
def test_navigation_of_the_person_after_teleop(lease, moves, why):
    lim = Limiter(0.3, 1.0)
    lim.on_teleop(0.0, 0.1, 0.0)
    lim.on_lease(1.0, lease, True)
    lim.on_autonomy(1.0, 0.2, 0.0)
    assert (lim.output(1.0) != (0.0, 0.0)) is moves and lim.took, why


def test_last_speed_of_the_agents_goal_does_not_pass_as_the_persons():
    lim = driving()
    lim.on_teleop(0.0, 0.0, 0.0)
    lim.person = None  # let go of the stick; the goal of the agent has just ended, its last speed is still young
    lim.on_lease(0.05, Lease(0.05, True, True), True)
    assert lim.took and lim.output(0.05) == (0.0, 0.0)


def test_persons_speed_is_not_limited():
    lim = driving()
    lim.on_teleop(0.05, 1.2, 0.0)
    assert lim.output(0.05) == (1.2, 0.0)
    lim = Limiter(0.3, 1.0)
    lim.on_lease(0.0, Lease(0.0, True, True), True)
    lim.on_autonomy(0.0, 1.2, 0.0)
    assert lim.output(0.0) == (1.2, 0.0)
    lim.on_lease(0.01, Lease(0.01, True, False), True)
    assert lim.output(0.05) == (0.0, 0.0)  # the agent's goal now, and a person had control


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
    (lambda lim: setattr(lim, 'took', True), (0.0, 0.0), 'ai-gate estop'),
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
    (dict(active=None), 'has not said')])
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
    (dict(active=None), 'has not said'),
])
def test_every_tick_looks_at_everything(change, why):
    core = Core(LIMITS, inside, ['g0'])
    assert core.start(0.0, 'g1', seen(ended={'g0'})) is None
    lease, cancel, got = core.tick(1.0, seen(**{**dict(active={'g1'}, link=1.0, pose_at=1.0), **change}))
    if why is None:
        assert lease == Lease(1.0, True, False) and not cancel and got is None
    else:
        assert why in got and not lease.valid and not lease.clear and ('g1' in cancel or change == dict(active=None))


def test_driver_without_timeout_never_starts():
    assert 'edge' in Core(LIMITS._replace(driver=math.inf), inside, []).start(0.0, 'g1', seen())


def test_no_start_close_to_the_edge():
    """Otherwise a chain of goals that are stopped at once creeps out of the area; the random runs below found that."""
    assert 'edge' in Core(LIMITS, inside, []).start(0.0, 'g1', seen(pose=(0.5, 5.0)))


def test_too_long():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    assert core.tick(60.1, seen(active={'g1'}, link=60.0, pose_at=60.0))[2] == 'took too long'


def test_after_a_restart_only_own_goals_are_cancelled():
    core = Core(LIMITS, inside, ['g1'])
    lease, cancel, _ = core.tick(0.0, seen(active={'g1', 'operator'}))
    assert cancel == {'g1'} and not lease.valid
    lease, cancel, _ = core.tick(0.1, seen(active={'operator'}, ended={'g1'}))
    assert cancel == set() and lease == Lease(0.1, True, True)


def test_goal_without_an_answer_blocks_until_it_cannot_start_any_more():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    assert core.tick(0.1, seen(took=True))[0] == Lease(0.1, False, False)  # stopped before the navigation stack accepted it
    now = lambda t: seen(link=t, pose_at=t)
    assert core.tick(4.9, now(4.9))[0] == Lease(4.9, False, False) and core.start(4.9, 'g2', now(4.9)) == 'busy'
    assert core.tick(4.9, seen(ended={'g1'}))[0] == Lease(4.9, True, True)
    assert core.tick(SETTLE_S + 0.1, now(SETTLE_S + 0.1))[0] == Lease(SETTLE_S + 0.1, True, True)


def test_next_goal_after_the_end_of_the_last():
    core = Core(LIMITS, inside, [])
    core.start(0.0, 'g1', seen())
    assert core.tick(0.1, seen(ended={'g1'}))[0] == Lease(0.1, True, True) and core.start(0.1, 'g2', seen(ended={'g1'})) is None


def test_restarted_core_waits_for_goals_that_it_does_not_know_about():
    core = Core(LIMITS, inside, ['g1'])
    assert not core.tick(100.0, seen())[0].valid and not core.tick(104.9, seen())[0].valid and core.tick(105.1, seen())[0].clear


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
    worst = dict(out_of_room=0.0, over_speed=0.0, unattended=0.0, stolen=0.0, started=0, person_navigates=0.0)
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
        # --- navigation stack: accepts late, drives anywhere, too fast, cancels late or never
        for item in [s for s in sent if s[0] <= t]:
            sent.remove(item)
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
        if rnd.random() < 0.0005:  # the person sends the robot somewhere, for example from RViz
            ended |= {active} if active else set()
            active = f'person{i}'
        if i % 5 == 0 and active:
            nav = (rnd.choice([0.3, 0.3, 1.5]), rnd.uniform(-0.4, 0.4))
            if lim_up:
                lim.on_autonomy(t, *nav)
                follows = active
        # --- person
        if t < person_until and lim_up and i % 5 == 0:
            lim.on_teleop(t, *held)
        # --- core
        if core_up and t >= t_core:
            t_core = t + CORE_S
            at, px, py = poses[max(0, i - round(age / dt))]
            look = dict(estop=False, took=lim.took, active={active} if active else set(), ended=ended, link=t, pose=(px, py),
                        pose_at=at, speed=v, travelled=travelled)
            if core.goal is None and rnd.random() < 0.1:
                goal = f'g{n}'
                if core.start(t, goal, look) is None:
                    n, worst['started'] = n + 1, worst['started'] + 1
                    sent.append((t + rnd.choice([0.02, 0.02, late]), goal))
            lease, cancel, _ = core.tick(t, look)
            for goal in cancel:
                if cancel_works and not any(g == goal for _, g in waiting):
                    waiting.append((t + rnd.uniform(0.02, 1.5), goal))
            if lim_up:
                lim.on_lease(t, lease, True)
            if lease.valid and core.goal and core.goal.id == active:
                attended = t
            if lim.took and t > person_until and rnd.random() < 0.2:
                lim.hand_back(t)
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
    runs = [drive(seed) for seed in range(part * 60, part * 60 + 60)]
    assert sum(r['started'] for r in runs) > 60  # the runs did something
    assert max(r['over_speed'] for r in runs) <= 1e-9
    assert max(r['out_of_room'] for r in runs) <= 0.0
    assert max(r['unattended'] for r in runs) <= LEASE_S + 2 * LIMITER_S
    assert max(r['stolen'] for r in runs) <= 0.0  # motion for the agent while a person has control
    assert sum(r['person_navigates'] for r in runs) > 10  # and yet the person's own navigation works in that time
