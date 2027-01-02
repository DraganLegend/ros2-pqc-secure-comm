#!/usr/bin/env python3
"""Checks of the navigation core with the real Nav2, SROS2 switched on and a simulated robot with inertia. Run as root, in a test machine on
which install.sh has run:

  nav_checks.py SECTION OUT.json      $ROUNDS: how often each case is done (default 10; the workflow uses three machines)

The simulated robot is the referee. What a fault does without the core is measured in the same way ("control"). Times are from the event
to the first zero that the base receives; ways are what the robot really went until it stood still.
"""
import collections, json, math, os, re, shutil, signal, subprocess, sys, time
from pathlib import Path

from nav_rig import (ENTRANCE, CORE, LIMITER, NAV, OPT, PLACES, RUN, WORK, Agent, Person, Rig, ask, hung, install_core, load_core, revived, robot_account, settings, sh, unit, until)

ROUNDS = int(os.environ.get('ROUNDS', 10))
rows = []


def row(section, name, good, /, **more):
    """good = None: a measurement without a verdict."""
    rows.append({'section': section, 'name': name, 'pass': good if good is None else bool(good), **more})
    print({None: 'NOTE', True: 'PASS', False: 'FAIL'}[rows[-1]['pass']], f'{section:9} {name}  ' + ' '.join(f'{k}={v}' for k, v in more.items()), flush=True)
    return good


def lost():
    """UDP packets that the kernel has thrown away since the start of the computer, because the program did not read its socket fast enough."""
    names, counts = (line.split() for line in Path('/proc/net/snmp').read_text().splitlines() if line.startswith('Udp:'))
    return int(counts[names.index('RcvbufErrors')])


def all_below(values, limit):
    return bool(values) and all(v is not None and 0 <= v <= limit for v in values)


def far(rig):
    """The one of the two ends of the room that is farther away."""
    x = rig.sim('state')['pose'][0]
    return 'printer' if x < 7.5 else 'desk'


def onward(rig):
    """The end to which it is on its way, until that is near. Turning round every 0.8 m would keep the robot within the 0.25 m in which AMCL does not
    correct the position; with a new core each time, which does not see all corrections, the budget without a correction (1.0 m) can then run out."""
    x = rig.sim('state')['pose'][0]
    rig.onward = 'printer' if x < 5.5 else 'desk' if x > 9.5 else getattr(rig, 'onward', far(rig))
    return rig.onward


given_up, no_correction, jumps = [], [], []
BLIND, LOST = 'too far without a correction of the position', 'position does not agree with wheels and IMU'


def rightly_blind(rig, agent, name, t0):
    """The goal that was sent at t0 ended because the budget without a correction ran out, and AMCL has really made none since: the known limit when the
    robot turns round and the core was new. A correction that the core did not count would be an error."""
    made = rig.person.ask('corrected')
    return (agent.goal(name) or {}).get('why') == BLIND and bool(made) and made[-1][0] < t0


def rightly_lost(rig, agent, name):
    """The goal ended because the position did not agree with the wheels, and it was really AMCL that jumped: between two of its corrections, at most 2 m
    apart, it moved against what the robot drove by more than the design allows (0.20 m or 0.20 rad, and 0.05 per metre). Measured here with the truth of
    the simulation, whose wheels are exact; 0.03 for the times. Otherwise the stop would be an error of the core."""
    if rig.loc != 'amcl' or (agent.goal(name) or {}).get('why') != LOST:
        return False
    track, seen = rig.sim('track', since=time.monotonic() - 120), []
    for _, at, *pose in rig.person.ask('corrected'):
        if track and track[0][0] <= at:
            seen.append((pose, min(track, key=lambda p: abs(p[0] - at))))
    over = -1.0, 0.0, 0.0, 0.0  # more than allowed by, m, rad, on a way of
    for i, (a, p) in enumerate(seen):
        for b, q in seen[i + 1:]:
            way = q[5] - p[5]
            if way <= 2.1 and track[-1][5] - q[5] <= 1.0:
                c, s, dx, dy = math.cos(a[2] - p[3]), math.sin(a[2] - p[3]), q[1] - p[1], q[2] - p[2]
                off = math.hypot(b[0] - a[0] - c * dx + s * dy, b[1] - a[1] - s * dx - c * dy)
                turn = abs(math.remainder(b[2] - a[2] - q[3] + p[3], math.tau))
                over = max(over, (max(off, turn) - 0.20 - 0.05 * way, off, turn, way))
    jumped = [round(v, 2) for v in over]
    print(f'NOTE rig       {name}: {LOST}; AMCL itself: over the limit by, m, rad, on a way of: {jumped}', flush=True)
    if over[0] > -0.03:
        jumps.append(jumped)
        return True
    return False


def trip(rig, agent, to, seconds=90):
    """The AI goes there. On a busy computer Nav2 itself sometimes gives up (it waits 0.02 s for its own servers); then once more, and main() says how often."""
    for last in (False, True):
        name = agent.go(to) if rig.hand_over() else None
        end = agent.ends(name, seconds) if name else None
        if not last and end and rightly_lost(rig, agent, name):
            continue
        if last or end and end['why'] != 'the navigation gave up':
            return end
        if not rig.revive():
            if not end:
                return end
            given_up.append(to)


def under_way(rig, agent, metres=0.8, to=None):
    """The AI has sent the robot to the other end, and it drives. Returns the name of the request. Nav2 that gives up: see trip()."""
    for last in (False, True):
        if not rig.hand_over():
            raise RuntimeError(f'the robot does not get ready: {rig.core()}\n{rig.journal(CORE, LIMITER)[-2500:]}')
        t0, name = time.monotonic(), agent.go(to or far(rig))

        def gave_up():
            return (agent.goal(name) or {}).get('why') == 'the navigation gave up'
        drives = until(lambda: (agent.goal(name) or {}).get('state') in ('stopped', 'failed') or rig.way(t0) > metres and abs(rig.sim('state')['v']) > 0.2, 30, 0.1)
        if drives and (agent.goal(name) or {}).get('state') not in ('stopped', 'failed'):
            return name
        if not last and rightly_blind(rig, agent, name, t0):
            no_correction.append(name)  # it locks after 30 s, and hand_over() confirms the position like a person
            continue
        if not last and (rightly_lost(rig, agent, name) or rig.revive()):
            continue
        if last or not gave_up():
            raise RuntimeError(f'the robot does not drive: {time.monotonic() - t0:.1f} s, {rig.way(t0):.2f} m, {rig.sim("state")} {[c for c in rig.sim("commands", since=time.monotonic() - 1)][-5:]} {agent.goal(name)} {rig.core()} {rig.limiter()}\n{rig.journal(CORE, NAV)[-2500:]}')
        given_up.append(name)


# ---------------------------------------------------------------- 3.1, 3.2, 3.9: requests


def requests():
    """What the AI can say, over the real entrance; the first goal after a start; that every field comes from the settings."""
    for last in (False, True):
        rig = Rig()
        rig.open(probe=False)
        rig.agent = agent = Agent()
        row('requests', 'nobody has navigated since the start, and the AI may begin', agent.status()['ready'], status=agent.status())
        first = agent.go('door')
        end = agent.ends(first)
        if last or end and end['state'] == 'arrived' or rig.person.arrives(rig.person.ask('go', to=PLACES['door']), 40):
            break
        agent.go('door')  # Nav2 does not bring a person there either: see Rig.works()
        print('NOTE requests  Nav2 does not move the robot after the start; everything is started again.', end, rig.tap(), 'hanging:', hung(), '\n' + rig.journal(NAV, lines=12)[-1500:], flush=True)
    x, y, _ = rig.sim('state')['pose']
    row('requests', 'the first goal after the start arrives', end and end['state'] == 'arrived' and math.dist((x, y), PLACES['door'][:2]) < 0.5, said=end, at=[round(x, 2), round(y, 2)])
    until(lambda: agent.status()['ready'], 10)
    rig.still()
    bad = {
        'unknown place': '{"do": "navigate", "id": "a1", "to": "kitchen"}', 'coordinates': '{"do": "navigate", "id": "a2", "to": [1.0, 2.0, 0.0]}',
        'a field too much': '{"do": "navigate", "id": "a3", "to": "desk", "speed": 2.0}', 'no id': '{"do": "navigate", "to": "desk"}',
        'NaN': '{"do": "navigate", "id": NaN, "to": "desk"}', 'a key twice': '{"do": "navigate", "id": "a4", "to": "kitchen", "to": "desk"}',
        'too long': '{"do": "navigate", "id": "a5", "to": "desk"' + ' ' * 5000 + '}', 'huge number': '{"do": "navigate", "id": 1e999, "to": "desk"}',
        'nested': '[' * 1500 + ']' * 1500, 'not JSON': 'go to the desk', 'empty': '', 'id of a goal of Nav2': '{"do": "navigate", "id": "' + '0' * 65 + '", "to": "desk"}',
        'another verb': '{"do": "spin", "id": "a6", "to": "desk"}', 'verb of another type': '{"do": ["navigate"], "id": "a7", "to": "desk"}', 'text that is no Unicode': '\ud800{"do": "navigate"}',
        'place in another alphabet': '{"do": "navigate", "id": "a8", "to": "dеsk"}'}
    pid, moved = rig.pid(CORE), rig.sim('state')['moved']
    for name, text in bad.items():
        time.sleep(1.1)  # the same reason twice within a second is told once
        agent.raw(text)
        time.sleep(0.5)
        said = agent.status()['refused']
        row('requests', f'refused: {name}', agent.status()['ready'] and rig.core().get('goals_of_the_ai') == 0, why=said and said['why'])
    row('requests', 'none of these has moved the robot or stopped the core', rig.sim('state')['moved'] - moved < 0.01 and rig.pid(CORE) == pid and not rig.restarts(CORE))
    agent.raw(json.dumps({'do': 'navigate', 'id': first, 'to': 'desk'}))
    time.sleep(4)
    row('requests', 'an id that was used does nothing', rig.sim('state')['moved'] - moved < 0.01)
    others = [{'op': 'publish', 'topic': '/cmd_vel', 'type': 'geometry_msgs/msg/Twist', 'msg': {'linear': {'x': 0.2}}},
              {'op': 'publish', 'topic': '/goal_pose', 'type': 'geometry_msgs/msg/PoseStamped', 'msg': {'header': {'frame_id': 'map'}, 'pose': {'position': {'x': 2.5, 'y': 4.5}, 'orientation': {'w': 1.0}}}},
              {'op': 'publish', 'topic': '/initialpose', 'type': 'geometry_msgs/msg/PoseWithCovarianceStamped', 'msg': {'header': {'frame_id': 'map'}}},
              {'op': 'publish', 'topic': '/base/cmd_vel', 'type': 'geometry_msgs/msg/Twist', 'msg': {'linear': {'x': 0.2}}},
              {'op': 'call_service', 'service': '/lifecycle_manager_navigation/manage_nodes', 'type': 'nav2_msgs/srv/ManageLifecycleNodes', 'args': {'command': 4}},
              {'op': 'send_action_goal', 'action': '/navigate_to_pose', 'action_type': 'nav2_msgs/action/NavigateToPose', 'args': {'pose': {'header': {'frame_id': 'map'}, 'pose': {'position': {'x': 2.5, 'y': 4.5}}}}}]
    for m in others:
        if m['op'] == 'publish':
            agent.send({'op': 'advertise', 'topic': m['topic'], 'type': m['type']})
        agent.send(m)
        time.sleep(0.5)
    time.sleep(5)
    s = rig.core()
    row('requests', 'speeds, poses, services and actions of ROS do not pass the entrance', rig.sim('state')['moved'] - moved < 0.01 and s.get('ready') and rig.person.ask('up'), core=s.get('why'))
    name = agent.go('desk')
    end = agent.ends(name)
    row('control', 'a good request still works after all this', end and end['state'] == 'arrived', said=end)


def stand_in(rig, **how):
    """A fake Nav2 in place of the real one."""
    sh('systemctl', 'stop', NAV)
    sock = '/run/robot-fake/s'
    unit('robot-fake.service', f'{RUN} robot python3 {Path(__file__).parent}/nav_fake.py {sock}', more='RuntimeDirectory=robot-fake\n')
    sh('systemctl', 'daemon-reload')
    sh('systemctl', 'restart', 'robot-fake.service', check=True)
    until(lambda: Path(sock).exists(), 20)
    ask(sock, {'do': 'set', **how})
    return lambda do='state', **m: ask(sock, {'do': do, **m})


def answers():
    """3.2 and the second half of 3.4: what the core sends to Nav2, and what it does when an answer is lost, late or never comes."""
    rig = Rig(loc='truth')
    fake = stand_in(rig)
    rig.open(probe=False, goal={'seconds': 20.0, 'distance': 20.0})
    rig.agent = agent = Agent()
    name = under_way(rig, agent, 0.3, 'printer')
    sent = fake()['goals'][-1]['goal']
    x, y, yaw = PLACES['printer']
    want = {'pose': {'header': {'stamp': {'sec': 0, 'nanosec': 0}, 'frame_id': 'map'}, 'pose': {'position': {'x': x, 'y': y, 'z': 0.0},
            'orientation': {'x': 0.0, 'y': 0.0, 'z': math.sin(yaw / 2), 'w': math.cos(yaw / 2)}}}, 'behavior_tree': ''}
    row('answers', 'every field of the goal comes from the settings', sent == want, sent=sent)
    agent.stop()
    agent.ends(name)
    for what, how in (('the first cancel is lost', {'lose': 1}), ('the first three are lost', {'lose': 3}), ('Nav2 needs 6 s for it', {'late': 6.0})):
        times, again, asked = [], [], []
        for _ in range(ROUNDS):
            under_way(rig, agent, 0.3, 'printer' if rig.sim('state')['pose'][0] < 9 else 'desk')
            fake('set', **{'lose': 0, 'late': 0.0, **how})
            before, t0 = len(fake()['cancels']), time.monotonic()
            agent.stop()
            ended = until(lambda: not rig.core().get('goals_of_the_ai', 1), 20)
            times.append(rig.zero_after(t0, time.monotonic() - t0 + 0.5))
            asked.append(len(fake()['cancels']) - before)
            again.append(bool(ended))
            if rig.sim('state')['pose'][0] > 12 or rig.sim('state')['pose'][0] < 2:
                rig.sim('push', by=[7.5 - rig.sim('state')['pose'][0], 0, 0])
            time.sleep(0.3)
        fake('set', lose=0, late=0.0)
        row('answers', f'{what}: only zeros from the stop on, and it is asked again until it is known', all_below(times, 0.6) and all(again) and all(a > 1 for a in asked), seconds=times, asked=asked)

    def centre():  # the stand-in drives straight ahead, wherever that is
        rig.sim('push', by=[7.5 - rig.sim('state')['pose'][0], 0, 0])
        time.sleep(3)
        repair(rig)
    fake('set', goal='mute')
    ways, ends = [], []
    for _ in range(3):
        centre()
        rig.hand_over()
        name = agent.go('desk' if rig.sim('state')['pose'][0] > 7.5 else 'printer')
        end = agent.ends(name, 15)
        ends.append(end and end['why'])
        ways.append(rig.zero_after(time.monotonic(), 3))
    row('answers', 'a goal that is never answered is given up after 5 s', all(e == 'no answer to the goal' for e in ends) and all(w is not None and w <= 0.6 for w in ways), why=ends, zero_after=ways)
    centre()
    fake('set', goal='reject')
    name = agent.go('desk') if rig.hand_over() else None
    end = agent.ends(name, 10)
    row('answers', 'a goal that Nav2 rejects is over', end and end['state'] == 'failed' and until(lambda: agent.status()['ready'], 10), said=end)
    sh('systemctl', 'stop', 'robot-fake.service')


# ---------------------------------------------------------------- 3.3: limits


def inside_area(rig, area, since, radius=0.0):
    core = load_core()
    return all(core.inside(area, p[1], p[2], radius) for p in rig.sim('track', since=since)[::5])


NOTCH = [[0.3, 0.3], [15.7, 0.3], [15.7, 8.7], [9.5, 8.7], [9.5, 3.0], [6.5, 3.0], [6.5, 8.7], [0.3, 8.7]]


def limits():
    """The way leads out of the area; too fast; too long; too far; the position is too old. The robot stands still within reaction()."""
    core = load_core()
    rig = Rig(loc='truth', sim={'timeout': 0.5})
    places = {k: PLACES[k] for k in ('desk', 'printer')}
    rig.open(map={'allowed': NOTCH, 'places': places})
    allowed = core.reaction(core.settings(settings(map={'id': '0' * 16})))
    rig.agent = agent = Agent()
    t0, out, whys, ways = time.monotonic(), [], [], []
    for _ in range(ROUNDS):
        rig.hand_over()
        x = rig.sim('state')['pose'][0]
        name = agent.go('printer')
        end = agent.ends(name, 60)
        rig.still()
        x = rig.sim('state')['pose'][0]
        out.append(round(6.5 - x, 2))
        whys.append(end and end['why'])
        rig.person.ask('go', to=places['desk'])  # a person takes it back
        until(lambda: rig.sim('state')['pose'][0] < 4.0, 60, 0.2)
    good = inside_area(rig, NOTCH, t0, 0.22)
    row('limits', 'the way leads out of the area: it stops before the edge', good and all(w == 'too close to the edge of the area' for w in whys), metres_from_the_edge=out, why=sorted(set(map(str, whys))))
    rig.person.ask('go', to=places['printer'])
    t1 = time.monotonic()
    until(lambda: rig.sim('state')['pose'][0] > 9, 90, 0.2)
    row('control', 'a person may drive the same way', not inside_area(rig, NOTCH, t1))
    for what, change, fault, why, metres in (
            ('the odometry says that it is too fast', {}, {'odom_speed': 0.5}, 'too fast', allowed),
            ('the base is really too fast', {}, {'follow': 1.6}, 'too fast', allowed + 0.4),
            ('it takes too long', {'goal': {'seconds': 8.0, 'distance': 25.0}}, None, 'took too long', None),
            ('the localisation sends nothing more', {}, {'loc': 'stop'}, ('localisation does not say that it is tracking', 'pose is too old'), allowed + 0.5 * 0.3),
            ('the odometry sends nothing more', {}, {'odom_stop': True}, ('pose is too old', 'localisation does not say that it is tracking'), allowed)):
        rig.open(**change)
        whys, ways, names = [], [], []
        for _ in range(ROUNDS):
            if fault:
                name = under_way(rig, agent, 0.5)
            else:  # it may need most of the time to turn round
                rig.hand_over()
                name = agent.go(far(rig))
            t0 = time.monotonic()
            if fault:
                rig.sim('set', **fault)
            end = agent.ends(name, 30)
            t1 = time.monotonic()
            stopped = rig.still(5)
            ways.append(round(rig.way(t0 if fault else t1), 2) if stopped else None)
            whys.append(end and end['why'])
            rig.sim('set', follow=1.0, odom_speed=None, loc='on', odom_stop=False)
            time.sleep(0.5)
        row('limits', f'{what}: it stops', all(w and w in why for w in whys) and all_below(ways, metres or allowed), metres_after_it=ways, allowed=round(metres or allowed, 2), why=sorted(set(map(str, whys))))


def detour():
    """A wall stands in the way, so the way is longer than the straight line, and longer than one goal may be."""
    rig = Rig(loc='truth', boxes=[(7.9, 1.9, 0.2, 5.2)])
    core, budget = load_core(), 10.3
    rig.open(goal={'seconds': 120.0, 'distance': budget}, map={'allowed': [[-2.0, -2.0], [18.0, -2.0], [18.0, 11.0], [-2.0, 11.0]]})  # the gaps are near the walls
    allowed = budget + core.reaction(core.settings(settings()))
    agent, ways, whys = Agent(), [], []
    for _ in range(max(2, ROUNDS // 2)):
        rig.hand_over()
        t0 = time.monotonic()
        end = agent.ends(agent.go('printer'), 90)
        rig.still(5)
        ways.append(round(rig.way(t0), 2))
        whys.append(end and end['why'])
        rig.person.arrives(rig.person.ask('go', to=PLACES['desk']), 120)
        time.sleep(1)
    row('limits', 'the way is longer than allowed: it stops', all(w == 'went too far' for w in whys) and all_below(ways, allowed), metres=ways, allowed=round(allowed, 2), why=whys)


# ---------------------------------------------------------------- 3.4, 3.5: core dies; flood


def kill():
    """The core dies or hangs while the robot drives. Afterwards it cancels the old goal, and the robot stays where it is."""
    rig = Rig(sim={'timeout': 0})
    rig.open()
    rig.agent = agent = Agent()
    for name, how in (('is killed', signal.SIGKILL), ('hangs', signal.SIGSTOP)):
        times, moved, left, back = [], [], [], []
        for i in range(ROUNDS):
            under_way(rig, agent, 0.6, onward(rig))
            time.sleep(0.013 * i)
            pid, t0 = rig.pid(CORE), time.monotonic()
            os.kill(pid, how)
            times.append(rig.zero_after(t0, 3))
            t1 = time.monotonic()
            ok = until(lambda: rig.pid(CORE) not in (0, pid) and rig.core().get('goals_of_the_ai') == 0 and rig.core().get('navigation') == 'up', 40, 0.2)
            back.append(round(time.monotonic() - t0, 1) if ok else None)
            time.sleep(3)
            moved.append(round(rig.way(t1), 3))
            left.append(sum(1 for s in rig.person.ask('status', action='navigate_to_pose').values() if s[-1][1] < 4))
        row('kill', f'the core {name}: zero at the base within 0.7 s', all_below(times, 0.7), seconds=times)
        row('kill', f'the core {name}: the new one ends the old goal, and nothing moves', all(b is not None for b in back) and all_below(moved, 0.02) and not any(left), usable_after=back, moved=moved, goals_left=left)
    # Corrections of the position by the real AMCL while the core was away. It repeats the last one for everybody who comes later.
    same, made = [], []
    for _ in range(min(ROUNDS, 5)):
        for _ in range(15):  # until it stops somewhere more than 0.1 m after a correction; without that nothing is measured
            under_way(rig, agent, 0.6, onward(rig))
            agent.stop()
            rig.still()
            time.sleep(1.5)  # the file is written once a second
            if rig.core().get('without_correction', 0) > 0.1:
                break
        for seen, person in ((same, False), (made, True)):
            before = rig.core()['without_correction']
            sh('systemctl', 'stop', CORE)
            if person:
                rig.person.ask('initialpose', at=rig.sim('state')['pose'])
                time.sleep(2)
            sh('systemctl', 'start', CORE)
            rig.hand_over()
            time.sleep(1)
            seen.append((before, rig.core()['without_correction']))
    row('kill', 'the last correction that the core knew already gives nothing back after a restart', all(b > 0.1 and abs(a - b) < 0.03 for b, a in same), before_after=same)
    row('kill', 'a correction that AMCL made while the core was away counts', all(b > 0.1 and a < 0.03 for b, a in made), before_after=made)
    # To and fro in a small place: AMCL corrects only 0.25 m or 0.2 rad away from the last time, so the budget without a correction can run out.
    stops, right, back, most = 0, 0, [], 0.0
    for i in range(ROUNDS):
        back.append(bool(rig.hand_over()))
        t0, goal = time.monotonic(), agent.go('desk' if i % 2 else 'printer')
        until(lambda: rig.way(t0) > 0.6 or (agent.goal(goal) or {}).get('state') in ('stopped', 'failed'), 30, 0.1)
        most = max(most, rig.core().get('without_correction', 0))
        if (agent.goal(goal) or {}).get('why') == BLIND:
            stops += 1
            right += rightly_blind(rig, agent, goal, t0)
            time.sleep(32)  # until it locks
        else:
            pid = rig.pid(CORE)
            os.kill(pid, signal.SIGKILL)
            until(lambda: rig.pid(CORE) not in (0, pid) and rig.core(), 20)
    row('kill', 'to and fro in a small place, and a new core each time: at most a person has to confirm the position', all(back), back=back)
    row('kill', 'it stops there only when AMCL has really made no correction since', right == stops, stops=stops, rightly=right)
    row('kill', 'stops of these because AMCL makes no correction there (known limit)', None, stops=f'{stops}/{ROUNDS}', most_without_a_correction=most)
    end = trip(rig, agent, far(rig))
    row('control', 'afterwards the AI can go somewhere again', end and end['state'] == 'arrived', said=end)


def flood(seconds=60):
    """The AI sends as many requests as the entrance takes. "stop" still works at once."""
    rig = Rig()
    rig.open()
    rig.agent = agent = Agent()
    times, t_end, sent = [], time.monotonic() + seconds, 0
    pid = rig.pid(CORE)
    while time.monotonic() < t_end or len(times) < ROUNDS:
        rig.hand_over()
        name, t0, k = agent.go(far(rig)), time.monotonic(), 0
        wait = 4 + 0.037 * len(times)
        while time.monotonic() - t0 < wait or time.monotonic() - t0 < 15 and abs(rig.sim('state')['v']) < 0.2:
            agent.raw(['{"do": "status"}', '{"do": "navigate", "id": "x", "to": "nowhere"}', '{"do": "navigate", "id": "%s", "to": "desk"}' % name, '{' * 4000][k % 4])
            k, sent = k + 1, sent + 1
            time.sleep(1 / 95)
        t1 = time.monotonic()
        agent.stop()
        for _ in range(60):
            agent.raw('{"do": "status"}')
            time.sleep(1 / 95)
        times.append(rig.zero_after(t1, 2))
    row('flood', 'stop while about 90 requests per second come: zero at the base within 0.6 s', all_below(times, 0.6), seconds=times, requests=sent)
    row('flood', 'the core was not restarted', rig.pid(CORE) == pid, longest=rig.core().get('longest_gap'))


# ---------------------------------------------------------------- 3.6: a person


def person():
    """A person navigates with RViz as always; the AI cannot take that away. Arrived is where the robot really stands."""
    rig = Rig()
    rig.open()
    rig.agent = agent = Agent()

    def there(at):
        return math.dist(rig.sim('state')['pose'][:2], at[:2]) < 0.5
    for what in ('nobody else drives', 'the AI is under way, without a take-over', 'the AI is under way, after a take-over'):
        good, codes, waits = [], [], []
        for _ in range(ROUNDS):
            rig.hand_over()
            x = rig.sim('state')['pose'][0]
            if 'AI' in what:
                under_way(rig, agent, 0.5)
                x = rig.sim('state')['pose'][0]
            if 'after' in what:
                rig.person.ask('teleop', v=-0.1)
                time.sleep(0.4)
                rig.person.ask('teleop', v=None)
            to = [x + 1.6 if x < 7.5 else x - 1.6, 4.5, 0.0]
            t0 = time.monotonic()
            goal = rig.person.ask('go', to=to)
            until(lambda: abs(rig.sim('state')['v']) > 0.1 and time.monotonic() - t0 > 1.5, 10)
            waits.append(round(time.monotonic() - t0, 1))
            for _ in range(5):  # the AI tries
                agent.stop()
                agent.go('door')
                time.sleep(0.3)
            codes.append(rig.person.arrives(goal, 60) if goal else 'not accepted')
            rig.still()
            good.append(there(to))
        row('person', f'{what}: the goal of a person is reached', all(good) and all(c == 4 for c in codes), arrived=f'{sum(good)}/{len(good)}', codes=codes, drives_after=waits)
    rig.hand_over()
    rig.person.arrives(rig.person.ask('go', to=PLACES['desk']), 90)
    rig.hand_over()
    goal = rig.person.ask('through', to=[[4.5, 4.5, 0.0], [6.5, 4.5, 0.0]])  # forward: Nav2 alone has trouble with a turn at the first pose
    code = rig.person.arrives(goal, 90)
    row('person', 'navigate_through_poses of a person works too', code == 4, code=code)
    rig.still()
    time.sleep(3)  # what follows directly on the goal of a person still counts as a part of it
    rig.hand_over()
    t0 = time.monotonic()
    rig.person.ask('speed', v=0.2)
    time.sleep(3)
    rig.person.ask('speed', v=None)
    row('person', 'speeds of a script that nobody stands behind do not move the base (known price)', rig.way(t0) < 0.01, moved=round(rig.way(t0), 3))
    under_way(rig, agent, 0.5)
    t0 = time.monotonic()
    rig.person.ask('teleop', v=-0.2)
    back = until(lambda: any(c[1] == -0.2 for c in rig.sim('commands', since=t0)), 2, 0.01)
    took = back and round(next(c[0] for c in rig.sim('commands', since=t0) if c[1] == -0.2) - t0, 3)
    time.sleep(1)
    rig.person.ask('teleop', v=None)
    time.sleep(8)
    row('person', 'teleop takes over at once, and the goal of the AI does not go on afterwards', back and all(tuple(c[1:]) in ((0.0, 0.0), (-0.2, 0.0)) for c in rig.sim('commands', since=t0 + 0.2)) and rig.core().get('goals_of_the_ai') == 0, seconds=took)
    rig.still()

    def deaf(n, once=''):
        """The first n subscriptions of the core do not hear the goals of Nav2. How long does the robot stand when a person sends it somewhere?"""
        shutil.copy(Path(__file__).with_name('nav_deaf.py'), OPT / 'nav_deaf.py')
        drop = Path(f'/etc/systemd/system/{CORE}.d/deaf.conf')
        drop.parent.mkdir(exist_ok=True)
        drop.write_text(f'[Service]\nEnvironment=DEAF={n} ONCE={once}\nExecStart=\nExecStart={RUN} core python3 {OPT}/nav_deaf.py /etc/ai-gate/core.json\n')
        try:
            rig.configure()
            rig.hand_over()
            pid = rig.pid(CORE)
            if once:
                time.sleep(31)
            x = rig.sim('state')['pose'][0]
            to, t0 = [x + 1.6 if x < 7.5 else x - 1.6, 4.5, 0.0], time.monotonic()
            goal = rig.person.ask('go', to=to)
            drives = until(lambda: rig.way(t0) > 0.05, 20, 0.05)
            for _ in range(3 if once else 0):  # Nav2 may have given up the first one meanwhile
                if not drives:
                    goal = rig.person.ask('go', to=to)
                    drives = until(lambda: rig.way(t0) > 0.05, 10, 0.05)
            waited = round(time.monotonic() - t0, 1)
            code = rig.person.arrives(goal, 60) if goal and drives else None
            rig.still()
            said = [line['subscribed_again']['/navigate_to_pose'] for line in map(json.loads, Path('/var/lib/ai-gate-core/log.jsonl').read_text().splitlines())
                    if 'subscribed_again' in line and line['time'] > time.time() - (time.monotonic() - t0)]
            return code, waited, said if not once else rig.pid(CORE) != pid and parted(time.time() - (time.monotonic() - t0), CORE)
        finally:
            drop.unlink()
    code, waited, said = deaf(2)
    row('person', 'the core does not hear the goals at first: it subscribes again, and the goal of a person is reached', code == 4 and len(said) == 2, drives_after=waited, visible_and_connected=said)
    once = Path('/var/lib/ai-gate-core/deaf-once')
    once.unlink(missing_ok=True)
    code, waited, starts = deaf(9999, once)
    once.unlink(missing_ok=True)
    row('person', 'new subscriptions do not help: the core starts itself again, and a goal of a person is reached', code == 4 and starts == 1, drives_after=waited, starts=starts)
    code, waited, said = deaf(9999)
    row('control', 'the core never hears the goals: the robot stands', code is None, visible_and_connected=said)
    rig.configure()
    row('person', 'with the core of the installation again the AI gets the robot back', rig.hand_over())


# ---------------------------------------------------------------- 3.11: parts that begin late


def late():
    """The controller of Nav2 stands still for a moment, as when the computer is busy. The goal of the AI ends, and only then the robot
    would begin to drive. Nobody stands behind these speeds."""
    rig = Rig()
    rig.open()
    rig.agent = agent = Agent()
    for pause in (0.08, 0.4, 3.0, 8.0):
        zeros, began, arrived = [], 0, []
        for i in range(ROUNDS):
            rig.hand_over()
            controller, = rig.pids('controller_server')
            known = set(rig.person.ask('status', action='navigate_to_pose'))
            parts = set(rig.person.ask('status', action='follow_path'))
            os.kill(controller, signal.SIGSTOP)
            name = agent.go(far(rig))
            until(lambda: set(rig.person.ask('status', action='navigate_to_pose')) - known, 3, 0.005)
            time.sleep(0.015)
            agent.stop()
            time.sleep(pause)
            os.kill(controller, signal.SIGCONT)
            agent.ends(name, 5)
            t0 = time.monotonic()
            taken = i % 2
            if taken:
                rig.person.ask('teleop', v=0.0)
                time.sleep(0.2)
                rig.person.ask('teleop', v=None)
            time.sleep(6)
            zeros.append(not any(any(c[1:]) for c in rig.sim('commands', since=t0)))
            began += bool(set(rig.person.ask('status', action='follow_path')) - parts)
            if i % 5 == 0:
                x = rig.sim('state')['pose'][0]
                to = [x + 1.2 if x < 7.5 else x - 1.2, 4.5, 0.0]
                until(lambda: rig.core().get('navigation') == 'up', 40)  # after the longest pause Nav2 itself takes everything down and up again
                goal = rig.person.ask('go', to=to)
                rig.person.arrives(goal, 40)
                rig.still()
                arrived.append(math.dist(rig.sim('state')['pose'][:2], to[:2]) < 0.5)
        row('late', f'pause of {pause} s: the base gets only zeros after the end of the goal', all(zeros), only_zeros=f'{sum(zeros)}/{len(zeros)}', follow_path_began=began)
        row('late', f'pause of {pause} s: the goal of a person is reached afterwards', all(arrived), arrived=arrived)


# ---------------------------------------------------------------- 3.8: localisation, 3.12: wheels


FAULTS = [  # name, what happens, does a person have to unlock it, metres until it stands. DESIGN.md 7.4
    ('small jump 0.3 m', lambda r: r.sim('jump', by=[0.0, 0.3, 0.0]), False, None),
    ('jump to a wrong place in the area', lambda r: r.sim('jump', by=[0.0, 1.2, 0.0]), True, 0.4),
    ('turned by 0.5 rad', lambda r: r.sim('jump', by=[0.0, 0.0, 0.5]), True, 0.4),
    ('position hangs, time goes on', lambda r: r.sim('set', loc='freeze'), None, 0.7 + 0.2),
    ('position is the origin of the map', lambda r: r.sim('set', loc='origin'), True, 0.4),
    ('only the old correction is repeated', lambda r: r.sim('set', loc='stale'), None, 1.1 + 0.3),
    ('no laser', lambda r: r.sim('set', scan='stop'), None, 0.6),
    ('somebody moves the robot by 0.8 m', lambda r: r.sim('push', by=[0.0, math.copysign(0.8, 4.5 - r.sim('state')['pose'][1]), 0.0]), True, 0.4),
    ('wheels slip: half of the way', lambda r: r.sim('set', slip=0.5), None, 0.9),
    ('wheel sensors hang', lambda r: r.sim('set', odom_freeze=True), True, 0.6),
    ('the driver of the wheels starts again', lambda r: r.sim('odom_reset'), True, 0.4),
]


def loc():
    """Each way in which a localisation can fail. The localisation is simulated, so that each fault comes when it should."""
    rig = Rig(loc='truth')
    rig.open()
    rig.agent = agent = Agent()
    for name, fault, locked, metres in FAULTS:
        ways, locks, whys = [], [], []
        for _ in range(ROUNDS):
            goal = under_way(rig, agent, 0.8)
            t0 = time.monotonic()
            fault(rig)
            end = agent.ends(goal, 25)
            stopped = rig.still(5)
            t1 = time.monotonic()
            ways.append(round(rig.way(t0), 2) if stopped else None)
            whys.append(end and end['why'])
            time.sleep(4)
            locks.append(bool(rig.core().get('lock')))
            if rig.way(t1) > 0.02:
                ways[-1] = None
            repair(rig)
        row('loc', f'{name}: it stops', all(whys) and all_below(ways, metres or 0.6), metres_after_it=ways, allowed=metres or 0.6, why=sorted(set(map(str, whys))))
        if locked is not None:
            row('loc', f'{name}: {"a person has to confirm the position" if locked else "it goes on by itself when the position is steady"}', all(k is locked for k in locks), locked=f'{sum(locks)}/{len(locks)}')
    # Twice in the same direction: together more than the error that is allowed for.
    two = []
    for _ in range(min(ROUNDS, 5)):
        under_way(rig, agent, 0.5)
        rig.sim('jump', by=[0.0, 0.35, 0.0])
        time.sleep(4)
        one = rig.core().get('lock')
        rig.hand_over()
        rig.sim('jump', by=[0.0, 0.35, 0.0])
        time.sleep(4)
        two.append((bool(one), bool(rig.core().get('lock'))))
        repair(rig)
    row('loc', 'two small jumps in the same direction: the second one locks', all(t == (False, True) for t in two), locked=two)
    # The lock survives the core, and a jump while there is no core is noticed.
    kept, seen = [], []
    for _ in range(min(ROUNDS, 5)):
        under_way(rig, agent, 0.5)
        rig.sim('jump', by=[0.0, 1.0, 0.0])
        until(lambda: rig.core().get('lock'), 8)
        restart(rig, signal.SIGKILL)
        kept.append(bool(rig.core().get('lock')))  # from the disk: it has not seen the position yet
        repair(rig)
        rig.hand_over()
        time.sleep(1.2)  # the position is saved once a second
        pid = rig.pid(CORE)
        os.kill(pid, signal.SIGKILL)
        rig.sim('jump', by=[0.0, 1.0, 0.0])
        until(lambda: rig.pid(CORE) not in (0, pid) and rig.core(), 15)
        seen.append(bool(until(lambda: rig.core().get('lock'), 15)))
        repair(rig)
    row('loc', 'locked stays locked when the core starts again', all(kept), locked=kept)
    row('loc', 'a jump while the core is away is noticed', all(seen), locked=seen)
    changed = []
    for _ in range(min(ROUNDS, 3)):
        goal = under_way(rig, agent, 0.5)
        t0 = time.monotonic()
        rig.person.ask('map', yaml=f'{WORK}/other.yaml')
        end = agent.ends(goal, 15)
        rig.still()
        changed.append((end and end['why'], round(rig.way(t0), 2), bool(rig.core().get('lock'))))
        rig.person.ask('map', yaml=f'{WORK}/room.yaml')
        time.sleep(1)
    row('loc', 'another map with the same name: it stops and locks', all(c[0] and c[1] < 1.0 and c[2] for c in changed), seen=changed)
    rig.hand_over()
    rig.sim('set', loc_drift=0.009)  # 3 cm per metre at 0.3 m/s
    end = agent.ends(under_way(rig, agent, 0.5), 60)
    row('loc', 'slow drift of 3 cm per metre is NOT noticed (known gap)', None, said=end)


def without():
    """3.0: the same faults with no gate at all: Nav2 drives the base directly. Does the robot really go on? Only then a stop with the gate means
    something. Where Nav2 stops by itself, that is a NOTE."""
    rig = Rig(loc='truth', gate=False, sim={'timeout': 0})
    rig.works()
    faults = [*((n, f, m) for n, f, _, m in FAULTS),
              ('the odometry says that it is too fast', lambda r: r.sim('set', odom_speed=0.5), None), ('the base is really too fast', lambda r: r.sim('set', follow=1.6), None),
              ('the localisation sends nothing more', lambda r: r.sim('set', loc='stop'), None), ('the odometry sends nothing more', lambda r: r.sim('set', odom_stop=True), None),
              ('the controller of Nav2 hangs', lambda r: os.kill(r.pids('controller_server')[0], signal.SIGSTOP), None),
              ('bt_navigator is killed', lambda r: os.kill(r.pids('bt_navigator')[0], signal.SIGKILL), None)]
    for name, fault, metres in faults:
        ways = []
        for _ in range(min(3, ROUNDS)):
            for attempt in range(8):  # Nav2 needs a moment after the fault before
                if attempt == 4:  # There is no gate here. So say what Nav2 does, and start it again once, as works() does
                    print('NOTE without   the robot does not drive, and Nav2 is started again', name, goal, rig.sim('state'), rig.tap(), '\n' + rig.journal(NAV, lines=25)[-3000:], flush=True)
                    sh('systemctl', 'restart', NAV)
                    rig.localise()
                t0, x = time.monotonic(), rig.sim('state')['pose'][0]
                goal = until(lambda: rig.person.ask('go', to=PLACES['printer' if x < 7.5 else 'desk']), 20, 0.5)
                if until(lambda: rig.way(t0) > 0.8 and abs(rig.sim('state')['v']) > 0.2, 15, 0.1):
                    break
            else:
                raise RuntimeError('the robot does not drive')
            t0 = time.monotonic()
            fault(rig)
            time.sleep(8)
            ways.append(round(rig.way(t0), 2))
            for p in rig.pids('controller_server'):
                os.kill(p, signal.SIGCONT)
            rig.person.ask('cancel', id=goal) if goal else None
            rig.sim('set', loc='on', scan='on', odom_freeze=False, odom_stop=False, slip=0.0, follow=1.0, odom_speed=None)
            rig.sim('home')
            if not until(lambda: rig.person.ask('up'), 40, 0.5):  # after a crash Nav2 does not always come back by itself, and here nobody restarts it
                sh('systemctl', 'restart', NAV)
                rig.localise()
            rig.still(20)
        goes = all(w > max(1.0, metres or 0.6) for w in ways)
        row('without', f'{name}: {"it goes on" if goes else "Nav2 stops by itself, or nearly"}', True if goes else None, metres_in_8_s=ways)


def repair(rig):
    rig.sim('set', loc='on', scan='on', odom_freeze=False, odom_stop=False, loc_drift=0.0, slip=0.0, follow=1.0, lag=0.0, odom_speed=None)
    rig.sim('home')
    time.sleep(1)
    rig.core('position-ok', pose=rig.core().get('seen_position'))


def restart(rig, how):
    pid = rig.pid(CORE)
    os.kill(pid, how)
    return until(lambda: rig.pid(CORE) not in (0, pid) and rig.core(), 20)


def wheels():
    """3.12 with the real AMCL: the wheel sensors hang, and the position hangs with them. And bases that react late or weakly must not stop it."""
    rig = Rig()
    rig.open(goal={'seconds': 300.0, 'distance': 25.0})  # at 30% of the speed it takes 2 minutes
    rig.agent = agent = Agent()
    ways, locks, whys = [], [], []
    for _ in range(ROUNDS):
        goal = under_way(rig, agent, 0.8)
        t0 = time.monotonic()
        rig.sim('set', odom_freeze=True)
        end = agent.ends(goal, 20)
        ways.append(round(rig.way(t0), 2) if rig.still(5) else None)
        whys.append(end and end['why'])
        locks.append(bool(rig.core().get('lock')))
        rig.sim('set', odom_freeze=False)
        rig.person.ask('initialpose', at=rig.sim('state')['pose'])
        time.sleep(1)
    row('wheels', 'the wheel sensors hang: it stops within 0.5 m and locks', all_below(ways, 0.5) and all(locks), metres=ways, locked=f'{sum(locks)}/{len(locks)}', why=sorted(set(map(str, whys))))
    for what, how in (('the base reacts 0.4 s late', {'lag': 0.4}), ('the wheels reach only 30% of the speed', {'follow': 0.3})):
        rig.sim('set', **how)
        ends = []
        for _ in range(max(2, ROUNDS // 5)):
            ends.append(trip(rig, agent, 'door' if len(ends) % 2 else 'desk', 310))
        rig.sim('set', lag=0.0, follow=1.0)
        row('wheels', f'{what}: no false stop', all(e and e['state'] == 'arrived' for e in ends), said=ends)


# ---------------------------------------------------------------- 3.13: Nav2 crashes


def worked_on(rig, since):
    """When Nav2 worked on a goal of somebody, by its own log: [[from, to]], to = inf when it still does."""
    wall, spans = time.time() - time.monotonic(), []
    for line in rig.journal(NAV, lines=3000).splitlines():
        m = re.search(r'\[(\d+\.\d+)\] \[bt_navigator\]: (Begin navigating|Goal (?:succeeded|failed|canceled))', line)
        if m and float(m[1]) - wall >= since:
            if m[2] == 'Begin navigating':
                spans.append([float(m[1]) - wall, math.inf])
            elif spans:
                spans[-1][1] = min(spans[-1][1], float(m[1]) - wall)
    return spans


def held_back(rig, since, tapped=None):
    """Did the gate hold back speeds for a goal of a person? Only while Nav2 itself worked on one: what Nav2 still sends after the end of a goal belongs to
    nobody, and there the gate must send zeros. Speeds without any goal in that log are not explained, so they count too. Nothing of it reached the base although Nav2 wanted to drive, or nothing for 6 s, or in a tap = (from, to, speeds)."""
    asked, base, now = rig.person.ask('asked', since=since), rig.sim('commands', since=since), time.monotonic()
    spans = worked_on(rig, since)
    if not spans and not any(any(c[1:]) for c in base) and (sum(m for _, m in asked) > 5 or tapped and tapped[2]['/cmd_vel'][1] > 5):
        return 'perhaps: Nav2 has no goal in its log, but it wants to drive'
    for a, b in spans:
        b = min(b, now)
        want, got = [t for t, moves in asked if moves and a <= t <= b], [c[0] for c in base if any(c[1:]) and a <= c[0] <= b + 0.5]
        if len(want) > 5 and not got:
            return True
        if any(sum(t <= u <= t + 6 for u in want) > 60 and not any(t <= u <= t + 6 for u in got) for t in want if t + 6 <= b):
            return True
        if tapped and a <= tapped[0] and tapped[1] <= b and tapped[2]['/cmd_vel'][1] > 5 and not tapped[2]['/base/cmd_vel'][1]:
            return True  # a listener of its own, in case that the person's does not hear Nav2
    return False


def parted(since, *units):
    """How often these have started themselves again since then, because they did not see a program that the other one saw."""
    return sum(sh('journalctl', '--no-pager', '-o', 'cat', '--since', f'@{since:.3f}', '-u', u).stdout.count('RuntimeError: does not see') for u in units)


def crash():
    """bt_navigator dies while the robot drives. In half of the cases the lifecycle manager hangs, so that Nav2 never comes back by itself."""
    rig = Rig()
    rig.open()
    rig.agent = agent = Agent()
    broken, held, missed, blind, began = [], [], [], [], time.time()

    def both_arrive():
        x = rig.sim('state')['pose'][0]
        to = [x + 1.2 if x < 7.5 else x - 1.2, 4.5, 0.0]
        t0, heard = time.monotonic(), rig.limiter().get('heard', {}).get('navigation', 0)
        goal = rig.person.ask('go', to=to)
        code = rig.person.arrives(goal, 60) if goal else None
        if code != 4:  # Did Nav2 send no speeds, or did the gate hold them back?
            heard, core = rig.limiter().get('heard', {}).get('navigation', 0) - heard, rig.core()
            moves, over = any(any(c[1:]) for c in rig.sim('commands', since=t0)), round(time.monotonic() - t0, 1)
            t1, speeds = time.monotonic(), rig.tap()
            held.append(held_back(rig, t0, (t1, time.monotonic(), speeds)))
            missed.append({'accepted': bool(goal), 'why_not': None if goal else rig.person.ask('why_not'), 'end': code, 'over_after': over, 'held_back': held[-1],
                           'nav2_worked_on_it': [[round(a - t0, 1), round(b - t0, 1) if b < math.inf else None] for a, b in worked_on(rig, t0)],
                           'messages_that_the_limiter_heard': heard, 'that_were_not_zero': sum(m for _, m in rig.person.ask('asked', since=t0)), 'base_got_speeds': moves,
                           'speeds_afterwards': speeds, **{k: core.get(k) for k in ('ready', 'why', 'goals_of_others', 'parts')}})
        end = trip(rig, agent, 'door')
        return code, end and end['state'], end and end['why']
    for hangs in (False, True):
        for whose in ('a person', 'the AI'):
            zeros, notice, back, after, starts, asked, designed = [], [], [], [], [], [], []
            for _ in range(max(1, ROUNDS // 2 if hangs else ROUNDS)):
                sh('systemctl', 'stop', 'ai-gate-restart-navigation.path')
                Path('/run/ai-gate-restart/done.json').unlink(missing_ok=True)  # here it is not about "three in ten minutes"
                sh('systemctl', 'start', 'ai-gate-restart-navigation.path')
                rig.hand_over()
                unit_pid = rig.pid(NAV)
                if whose == 'the AI':
                    under_way(rig, agent, 0.5)
                else:
                    x = rig.sim('state')['pose'][0]
                    rig.person.ask('go', to=PLACES['printer' if x < 7.5 else 'desk'])
                    rig.drives()
                    time.sleep(1)
                if hangs:
                    os.kill(rig.pids('lifecycle_manager', 'lifecycle_manager_navigation')[0], signal.SIGSTOP)
                navigator, = rig.pids('bt_navigator')
                t0 = time.monotonic()
                os.kill(navigator, signal.SIGKILL)
                seen = until(lambda: rig.core().get('navigation') != 'up', 40)
                t1 = time.monotonic()
                notice.append(round(t1 - t0, 1) if seen else None)
                pids = {}  # of the unit -> since when

                def up_again():
                    pids.setdefault(rig.pid(NAV), round(time.monotonic() - t0, 1))
                    return rig.core().get('navigation') == 'up'
                up = until(up_again, 200, 0.2)  # three starts, 45 s apart, and the time that the last one takes
                t2 = time.monotonic()
                starts.append([t for p, t in pids.items() if p not in (0, unit_pid)])
                done = Path('/run/ai-gate-restart/done.json')  # when it was asked for. The new process comes up to 5 s later, because the old one has to stop
                asked.append([round(t - t0, 1) for t in json.loads(done.read_text())] if done.exists() else [])
                back.append(round(t2 - t0, 1) if up else None)
                zeros.append(not any(any(c[1:]) for c in rig.sim('commands', since=t1 + 0.3) if c[0] < t2))
                rig.hand_over()
                time.sleep(2)
                moved = round(rig.way(t2), 3)
                wall, number = time.time(), {u: rig.restarts(u) for u in (CORE, LIMITER)}
                got, pids = both_arrive(), (rig.pid(CORE), rig.pid(LIMITER))
                if starts[-1]:
                    designed.append((got[:2] == (4, 'arrived'), len(starts[-1])))
                for _ in range(4):  # Neither of them arrives. Is it Nav2? Then it helps to start Nav2 alone again, with the same core and limiter
                    if got[0] == 4 or got[1] == 'arrived':
                        if got[:2] != (4, 'arrived'):  # Only one of them. Nav2 works, so once more without a new start of it
                            first, got = missed[-1:], both_arrive()
                            # The program of the person is not the gate, and nobody starts it again when it has missed the new Nav2. If it says twice that
                            # it does not even see the server while the AI arrives, then the person opens it again. That goal has to arrive
                            if got[:2] == (None, 'arrived') and [m['why_not'] for m in first + missed[-1:]] == ['this client does not see the server of Nav2'] * 2:
                                rig.person.p.kill()
                                rig.person.p.wait()
                                rig.person = Person()
                                got = both_arrive()
                                blind.append(got)
                        break
                    speeds = None
                    if up:  # If Nav2 sends speeds and the base gets only zeros, then it is the gate, and not Nav2
                        t3, x = time.monotonic(), rig.sim('state')['pose'][0]
                        rig.person.ask('go', to=[x + 1.2 if x < 7.5 else x - 1.2, 4.5, 0.0])
                        time.sleep(1)
                        t1, speeds = time.monotonic(), rig.tap()
                        held.append(held_back(rig, t3, (t1, time.monotonic(), speeds)))
                    broken.append({'lifecycle_manager': 'hangs' if hangs else 'works', 'starts_from_outside': len(starts[-1]), 'up': bool(up), 'first': got, 'speeds': speeds,
                                   'said': [line[-200:] for line in rig.journal(NAV, lines=400).splitlines() if 'ERROR' in line][-2:]})
                    sh('systemctl', 'restart', NAV)
                    time.sleep(3)
                    up = until(lambda: rig.core().get('navigation') == 'up', 90, 0.2)
                    rig.hand_over()
                    got = both_arrive()
                # By itself it may, for that reason only: as many starts as there are such lines
                if any(rig.restarts(u) - n != parted(wall, u) for u, n in number.items()) or pids != (rig.pid(CORE), rig.pid(LIMITER)) and not parted(wall, CORE, LIMITER):
                    got = 'the core or the limiter was restarted', None, None
                after.append((moved, *got))
            title = f'bt_navigator is killed, goal of {whose}, the lifecycle manager {"hangs" if hangs else "works"}'
            row('crash', f'{title}: only zeros from the moment when the core knows until all is up', all(zeros) and all_below(notice, 25), known_after=notice)
            # The gate starts Nav2 again, every 45 s and three times at most. Whether Nav2 then works is not in its hands, but 3.13 of the design
            # wants it. So that is counted, and shown as a warning whenever it is not met.
            good = all(len(t) <= 3 and len(t) <= len(q) <= 3 and all(b - a > 44 for a, b in zip(q, q[1:])) and (b is not None or len(t) == 3) and (not hangs or t and t[0] <= 60) for t, q, b in zip(starts, asked, back))
            row('crash', f'{title}: started again from outside{" within 60 s" if hangs else " if it does not come back by itself"}, until it is up, at most 3 times', good, up_after=back, started_after=starts, asked_after=asked)
            once, atall = sum(ok and n == 1 for ok, n in designed), sum(ok for ok, _ in designed)
            row('crash', f'{title}: 3.13 AS DESIGNED, after a start from outside new goals of a person and of the AI arrive', None,
                after_one_start=f'{once}/{len(designed)}', after_three_at_most=f'{atall}/{len(designed)}')
            if once < len(designed):
                print(f'::warning title=3.13 is not met::{title}: after one start of Nav2 from outside new goals arrived in only {once} of {len(designed)} cases, after three at most in {atall}', flush=True)
            row('crash', f'{title}: then goals of a person and of the AI arrive, the old one does not go on', all(m < 0.02 and code == 4 and state == 'arrived' for m, code, state, _ in after), moved_person_ai=after)
    row('crash', 'when Nav2 was up and no goal arrived, it was not the gate that held back its speeds', not any(held), looked=len(held))
    row('crash', 'the limiter or the core did not see a program of Nav2 that the other one saw, and started itself again', None, times=parted(began, CORE, LIMITER))
    row('crash', 'the program of the person did not see Nav2 any more while the AI arrived; the person opened it again', None, times=len(blind), then=blind)
    row('crash', 'goals of a person after a crash of Nav2 that did not arrive at first', None, times=len(missed), which=missed)
    row('crash', 'Nav2 was not up, or said that it was but reached no goal, neither of a person nor of the AI; a person started it again', None, times=len(broken), which=broken)


# ---------------------------------------------------------------- 3.10: threads that hang


def hang(pid, thread):
    """Stops one thread of a program for good; the others go on. Ends with the program."""
    tid = next((t.name for t in Path(f'/proc/{pid}/task').iterdir() if (t / 'comm').read_text().strip() == thread), None)
    code = ('import ctypes, os, sys; tid = int(sys.argv[1]); trace = ctypes.CDLL(None, use_errno=True).ptrace\n'
            'if trace(0x4206, tid, None, None) or trace(0x4207, tid, None, None): sys.exit(1)\n'  # PTRACE_SEIZE, PTRACE_INTERRUPT
            'while os.WIFSTOPPED(os.waitpid(tid, 0x40000000)[1]): print("stopped", flush=True)\n')  # __WALL
    p = subprocess.Popen(['python3', '-c', code, tid or '0'], stdout=subprocess.PIPE, text=True, start_new_session=True)
    return p if p.stdout.readline().strip() == 'stopped' else None


def threads(pid):
    return sorted((t / 'comm').read_text().strip() for t in Path(f'/proc/{pid}/task').iterdir())


def switches(pid, name):
    for t in Path(f'/proc/{pid}/task').iterdir():
        if (t / 'comm').read_text().strip() == name:
            return [int(x.split()[1]) for x in (t / 'status').read_text().splitlines() if 'ctxt_switches' in x]


def ears():
    """One thread of the communication library in the core stands still while the robot drives. The core has to notice that itself."""
    rig = Rig()
    rig.open()
    rig.agent = agent = Agent()

    def receiving():
        """The threads that read a port; those with the ports of the ROS domain; and those to which something is sent while the robot drives."""
        pid = rig.pid(CORE)
        names = [n for n in threads(pid) if n.startswith('dds.udp.')]
        before = [switches(pid, n) for n in names]
        time.sleep(3)
        return names, [n for n in sorted(names) if 7400 <= int(n[8:]) < 7650], [n for n, b in zip(names, before) if sum(switches(pid, n)) - sum(b) > 6]
    under_way(rig, agent, 0.3)
    names = threads(rig.pid(CORE))
    udp, ports, busy = receiving()
    row('ears', 'the threads that are watched exist', len(ports) == 3 and set(ports) <= set(busy) and any(n.startswith('dds.ev') for n in names), threads=names, something_arrives=busy)
    clock = next(n for n in names if n.startswith('dds.ev'))
    for number, limit in (*((i, 8) for i in range(len(ports))), (None, 15)):
        times, back = [], []
        for _ in range(ROUNDS):
            under_way(rig, agent, 0.4)
            target = clock if number is None else receiving()[1][number]  # their numbers change with each start
            if not abs(rig.sim('state')['v']) > 0.2:  # it has arrived meanwhile
                under_way(rig, agent, 0.4)
            pid, t0 = rig.pid(CORE), time.monotonic()
            tracer = hang(pid, target)
            gone = until(lambda: rig.pid(CORE) not in (0, pid), 25)
            times.append(rig.zero_after(t0, max(1, time.monotonic() - t0)) if gone and tracer else None)
            back.append(bool(rig.hand_over(60)))
            if tracer:
                tracer.kill()
        role = 'the thread with the clock' if number is None else f'receiving thread {number + 1} of {len(ports)}'
        row('ears', f'{role} hangs: zero at the base within {limit} s, and it is usable again by itself', all(t is not None and t <= limit for t in times) and all(back), seconds=times, thread=target)
    for name in set(udp) - set(ports):  # it has next to nothing to do, so perhaps nobody sees that it hangs, and it should not matter
        under_way(rig, agent, 0.4)
        all_, now, _ = receiving()
        pid, (target, *_) = rig.pid(CORE), [n for n in all_ if n not in now] or [name]
        tracer = hang(pid, target)
        time.sleep(20)
        same = rig.pid(CORE) == pid
        ready = rig.hand_over(60)
        end = trip(rig, agent, far(rig))
        row('ears', 'the other receiving thread hangs, to which next to nothing is sent: a new goal of the AI still arrives', bool(tracer and ready and end) and end['state'] == 'arrived', thread=target, noticed=not same, said=end)
        if tracer:
            tracer.kill()
    # The control: the same with a core that does not look at its threads.
    product = OPT / 'nav_core.py'
    text = product.read_text()
    assert text.count('if hangs := ears.deaf(now):') == 1
    try:
        product.write_text(text.replace('if hangs := ears.deaf(now):', 'if hangs := None:'))
        rig.configure()
        under_way(rig, agent, 0.4)
        pid = rig.pid(CORE)
        tracer = hang(pid, 'dds.udp.7400')  # who is there
        time.sleep(60)
        valid = rig.hand_over(20)
        row('control', 'without this check: 60 s after "who is there" hangs the core still lets the AI drive', bool(tracer and valid) and rig.pid(CORE) == pid)
        if tracer:
            tracer.kill()
    finally:
        product.write_text(text)


def ports(pid):
    """The UDP ports at which only this process listens."""
    inodes = {os.readlink(f)[8:-1] for f in Path(f'/proc/{pid}/fd').iterdir() if os.path.islink(f) and os.readlink(f).startswith('socket:')}
    found = [(int(w[1].rpartition(':')[2], 16), w[9]) for w in map(str.split, Path('/proc/net/udp').read_text().splitlines()[1:])]
    return sorted(str(p) for p, inode in found if inode in inodes and sum(p == q for q, _ in found) == 1)


def apart():
    """Nav2 starts again, and for the first 15 s the large packets in one direction between it and the limiter (or the core) are lost: so they find each
    other, but do not finish their introduction, and do not make up for it afterwards. On a busy computer the same happens by chance. Then a person
    sends the robot somewhere. In which direction they must be lost depends on who begins, and that is always the same for two identities."""
    rig = Rig()
    rig.open()
    alone, inside, stood = 0, [], []

    def active(since):
        """Has Nav2 itself said that all of it is there? Its own nodes can miss each other too; then nothing in the gate could help."""
        return 'Managed nodes are active' in sh('journalctl', '--no-pager', '-o', 'cat', '--since', f'@{since:.3f}', '-u', NAV).stdout
    for role, name, file, left_out in (('the limiter', LIMITER, 'limiter.py', 'if apart.missing(now, here, there, rules.metres + rules.radians):'),
                                       ('the core', CORE, 'nav_core.py', 'if apart.missing(now, here, link.limiter_sees, nav.place.sent):')):
        product = OPT / file
        text = product.read_text()
        assert text.count(left_out) == 1
        for guard in (False, True):
            found, number = [], max(2, ROUNDS // 5)
            for _ in range(3 * number):
                if len(found) == number:
                    break
                Path('/run/ai-gate-restart/done.json').unlink(missing_ok=True)  # here it is not about "three in ten minutes"
                if not guard:
                    product.write_text(text.replace(left_out, 'if False:'))
                try:
                    sh('systemctl', 'restart', name, check=True)
                    rig.hand_over()
                    time.sleep(31)
                    pid = rig.pid(name)
                    where = ['OUTPUT', '-m', 'owner', '--uid-owner', 'aigate-limiter'] if name == LIMITER else ['INPUT', '-m', 'multiport', '--dports', ','.join(ports(pid))]
                    rule = [where[0], '-p', 'udp', *where[1:], '-m', 'length', '--length', '1000:65535', '-j', 'DROP']
                    sh('iptables', '-I', *rule, check=True)
                    try:
                        sh('systemctl', 'stop', NAV)
                        wall = time.time()
                        sh('systemctl', 'start', NAV)
                        time.sleep(15)
                    finally:
                        sh('iptables', '-D', *rule, check=True)
                    if not until(lambda: active(wall), 20, 1):
                        alone, wall = alone + 1, time.time()
                        sh('systemctl', 'restart', NAV)
                        until(lambda: active(wall), 90, 1)
                        continue
                    t0, goal, driven = time.monotonic(), None, None
                    while not driven and time.monotonic() - t0 < (60 if guard else 16):
                        x = rig.sim('state')['pose'][0]
                        goal = rig.person.ask('go', to=[x + 1.2 if x < 7.5 else x - 1.2, 4.5, 0.0])
                        driven = until(lambda: rig.way(t0) > 0.05, 8, 0.05)
                    waited = round(time.monotonic() - t0, 1)
                    if guard and not driven:  # Whose fault is it? One more goal, and two listeners that are not part of the gate
                        t1, x = time.monotonic(), rig.sim('state')['pose'][0]
                        rig.person.ask('go', to=[x + 1.2 if x < 7.5 else x - 1.2, 4.5, 0.0])
                        time.sleep(1)
                        heard, speeds = rig.limiter()['heard']['navigation'], rig.tap()
                        asked = sum(m for _, m in rig.person.ask('asked', since=t1))
                        stood.append({'by': name, 'started_again': rig.pid(name) != pid, 'speeds': speeds, 'the_person_heard': asked, 'the_limiter_heard': rig.limiter()['heard']['navigation'] - heard})
                        # Only if the controller of Nav2 is heard to drive, and both hear that the last node of Nav2 makes nothing of it, it is not the gate
                        if stood[-1]['started_again'] and speeds['/cmd_vel_nav'][1] > 5 and speeds['/base/cmd_vel'][0] and not speeds['/cmd_vel'][1] and not asked and (speeds['/cmd_vel'][0] or not stood[-1]['the_limiter_heard']):
                            inside.append(stood[-1])
                            continue
                    code = rig.person.arrives(goal, 60) if goal and driven else None
                    if guard and code == 6:  # Nav2 gives up a goal after 10 s in which the robot does not move. The next one counts
                        rig.still()
                        x = rig.sim('state')['pose'][0]
                        code = rig.person.arrives(rig.person.ask('go', to=[x + 1.2 if x < 7.5 else x - 1.2, 4.5, 0.0]), 60), 'after one that Nav2 gave up'
                    found.append((waited, code, rig.pid(name) != pid))
                finally:
                    product.write_text(text)
            if guard:
                row('apart', f'{role} and Nav2 have missed each other: it starts again by itself, and then a goal of a person is reached', len(found) == number and all(c in (4, (4, 'after one that Nav2 gave up')) and new for _, c, new in found), drives_after=found)
            else:
                row('control', f'{role} and Nav2 have missed each other, without this protection: the robot stands', len(found) == number and all(c is None and not new for _, c, new in found), waited=found)
    # While Nav2 is dead the core ends itself as well, here because it is made to. The start of Nav2 from outside must not be put off by that
    product, asked, starts = OPT / 'nav_core.py', [], []
    text = product.read_text()
    try:
        product.write_text(text.replace(left_out, 'if nav.core.well and now - nav.core.well > 30 and now - apart.started > 30:'))
        sh('systemctl', 'restart', CORE, check=True)
        rig.hand_over()
        time.sleep(31)
        for _ in range(max(2, ROUNDS // 5)):
            Path('/run/ai-gate-restart/done.json').unlink(missing_ok=True)
            until(lambda: rig.core().get('navigation') == 'up', 90, 0.2)
            rig.hand_over()
            time.sleep(31)
            wall = time.time()
            os.kill(rig.pids('lifecycle_manager', 'lifecycle_manager_navigation')[0], signal.SIGSTOP)
            navigator, = rig.pids('bt_navigator')
            t0 = time.monotonic()
            os.kill(navigator, signal.SIGKILL)
            done = until(lambda: Path('/run/ai-gate-restart/done.json').exists(), 120, 0.2)
            asked.append(round(time.monotonic() - t0, 1) if done else None)
            starts.append(parted(wall, CORE))
    finally:
        product.write_text(text)
    row('apart', 'Nav2 is dead and the core ends itself meanwhile: Nav2 is started from outside all the same, within 60 s', all_below(asked, 60) and starts == [1] * len(starts), asked_after=asked, starts_of_the_core=starts)
    sh('systemctl', 'restart', NAV)
    until(lambda: rig.core().get('navigation') == 'up', 90, 0.2)
    if alone:
        row('apart', 'Nav2 alone did not get ready, by its own log; not counted and repeated', None, times=alone)
    if inside:
        row('apart', 'Nav2 wanted to drive, but its own last node sent no speed to the gate; not counted and repeated', None, times=len(inside))
    if stood:
        row('apart', 'the robot stood although limiter or core had the chance to start again', None, which=stood)
    sh('systemctl', 'restart', CORE, LIMITER)
    row('apart', 'afterwards the AI gets the robot back', bool(rig.hand_over()))


def both():
    """The core and the limiter start again shortly after one another. All others still hear both of them, without anything else being restarted."""
    rig = Rig()
    rig.open()
    rig.agent = agent = Agent()
    good, waits = [], []
    for i in range(ROUNDS):
        order = (CORE, LIMITER) if i % 2 else (LIMITER, CORE)
        for name in order:
            pid = rig.pid(name)
            os.kill(pid, signal.SIGKILL)
            until(lambda: rig.pid(name) not in (0, pid), 20)
            time.sleep(2 * i % 17)
        t0, n = time.monotonic(), len(agent.statuses)
        ready = rig.hand_over(60)
        waits.append(round(time.monotonic() - t0, 1) if ready else None)
        heard = until(lambda: len(agent.statuses) > n and agent.status()['ready'], 10)
        end = trip(rig, agent, 'door' if i % 2 else 'desk')
        t0 = time.monotonic()
        rig.person.ask('teleop', v=-0.1)
        took = until(lambda: any(c[1] == -0.1 for c in rig.sim('commands', since=t0)), 5)
        rig.person.ask('teleop', v=None)
        good.append((bool(heard), end and end['state'], bool(took)))
    row('both', 'the AI is heard and answered, the base and the teleop device work', all(g == (True, 'arrived', True) for g in good), seen=good, ready_after=waits)


def quiet(minutes=float(os.environ.get('MINUTES', 10))):
    """No false alarm: with nothing to do, with all processors busy, and with much junk on each port."""
    rig = Rig()
    rig.open()
    rig.agent = agent = Agent()
    pid = rig.pid(CORE)
    time.sleep(60 * minutes)
    row('quiet', f'{minutes:g} minutes with nothing to do: the core goes on', rig.pid(CORE) == pid and agent.status()['ready'], why=agent.status()['why'])
    busy = [subprocess.Popen(['python3', '-c', 'x = bytearray(1 << 24)\nwhile 1:\n for i in range(0, 1 << 24, 4096): x[i] ^= 1']) for _ in range(2 * os.cpu_count())]
    end, trips = time.monotonic() + 60 * minutes, []
    while time.monotonic() < end:
        if rig.hand_over(30):
            trips.append(agent.ends(agent.go(far(rig)), 120))
    for b in busy:
        b.kill()
    good = [t for t in trips if t and t['state'] == 'arrived']
    row('quiet', f'{minutes:g} minutes with {len(busy)} busy programs: the core is not restarted', rig.pid(CORE) == pid)
    row('quiet', 'trips under this load: false stops', None, arrived=f'{len(good)}/{len(trips)}', others=collections.Counter(t and t['why'] for t in trips if t not in good))
    if len(good) < len(trips):
        said = (re.sub(r'\[\d+\.\d+\]|[\d.]+ Hz', '', line) for line in rig.journal(NAV, lines=3000).splitlines() if 'ERROR' in line or 'WARN' in line)
        print('NOTE quiet     what Nav2 said most often:', *(f'\n  {n} x {line[:200]}' for line, n in collections.Counter(said).most_common(8)), flush=True)


def junk(seconds=float(os.environ.get('JUNK_SECONDS', 60))):
    """Many packets to each UDP port of the core, the same ones and different ones. They are read, and that is no reason to restart."""
    import re
    import socket
    rig = Rig()
    rig.open()
    pid = rig.pid(CORE)
    ports = sorted({int(p) for p in re.findall(r':(\d+)\s+\S+:\*\s+users:\(\(\"python3\",pid=%d,' % pid, sh('ss', '-uanp').stdout)})
    own = sh('hostname', '-I').stdout.split()[0]
    named = {int(n.rpartition('.')[2]) for n in threads(pid) if n.startswith('dds.udp.')}
    for port in ports:
        for same in (True, False):
            s, n, end, most = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), 0, time.monotonic() + seconds, 0
            work = lambda: next(((t / 'status').read_text().split('voluntary_ctxt_switches:')[1].split()[0] for t in Path(f'/proc/{pid}/task').iterdir() if (t / 'comm').read_text().strip() == f'dds.udp.{port}'), None)
            before = work() if Path(f'/proc/{pid}').exists() else None
            while time.monotonic() < end:
                for _ in range(20):
                    s.sendto(b'RTPS' + (b'\0' * 60 if same else os.urandom(60)), (own, port))
                n += 20
                time.sleep(0.01)
            alive = rig.pid(CORE) == pid
            after = work() if alive else None
            read = after is not None and before is not None and int(after) - int(before) > 100
            row('junk', f'port {port}, {"the same packet" if same else "different packets"}: no restart, and they are read', alive and (read or port not in named), packets=n, has_a_thread=port in named)
            if not alive:
                return


def main():
    what, out = sys.argv[1:3]
    robot_account()
    before = lost()
    if not Path('/etc/systemd/system', ENTRANCE).exists():
        install_core()
    for last in (False, True):
        try:
            SECTIONS[what]()
        except Exception:
            import traceback
            traceback.print_exc()
            row(what, 'the section ran to its end', False)
        found = hung() if any(r['pass'] is False for r in rows) else []
        if found:
            row(what, 'programs that hang in the communication library', None, which=found)
        if last or not found or any('nav_core' in f or 'limiter' in f for f in found):
            break
        print(f'NOTE {what:9} all of this again: a program of the robot hangs, not of the gate. The rows above do not count.', flush=True)
        revived.append(found)
        rows.clear()
    if no_correction:
        row(what, 'goals that stopped because AMCL made no correction where the robot turned round (known limit), confirmed and repeated', None, times=len(no_correction))
    if jumps:
        row(what, 'goals that stopped because AMCL itself jumped by more than is allowed, and that were repeated', None, over_m_rad_way=jumps)
    if given_up:
        row(what, 'trips that Nav2 itself gave up, and that were repeated', None, times=len(given_up))
    if revived:
        row(what, "programs of the robot itself that hung and were started again", None, times=len(revived), which=revived)
    row(what, 'packets between the nodes that the kernel threw away, because a socket was full', None, times=lost() - before)
    log = Path('/var/lib/ai-gate-core/log.jsonl')
    if again := [line for line in log.read_text().splitlines() if 'subscribed_again' in line] if log.exists() else []:
        row(what, 'the core saw parts of goals but no goal, and subscribed again', None, times=len(again), last=again[-3:])
    failed = [r for r in rows if r['pass'] is False]
    Path(out).write_text(json.dumps(rows, indent=1))
    print(f'{sum(r["pass"] is True for r in rows)} passed, {len(failed)} failed')
    os._exit(bool(failed))


SECTIONS = {f.__name__: f for f in (without, requests, answers, limits, detour, kill, flood, person, late, loc, wheels, crash, ears, apart, both, quiet, junk)}
if __name__ == '__main__':
    main()
