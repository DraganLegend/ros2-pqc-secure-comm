"""The parts of ../nav_core.py around the rules: requests, budget, settings, files, adapters, and the Navigator with a Nav2 made of a few lines.
The rules themselves are tested by motion/on_product.py. Needs no ROS.

"policy:" marks what comes from review/agent-gate-architecture/policy/test_spec.py. 81 of its 169 cases are about named places, the area, the
budget, strict parsing or preconditions and have a counterpart here or in nav_checks.py. The other 88 do not apply, because step 3 has no
such thing: free motion, Spin, BackUp, arm, approvals, envelope, reading topics, covariance, battery, zones, YAML.
"""
import json, math, os, pathlib, random, socket, sys, types

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import nav_core  # noqa: E402
import restart_navigation  # noqa: E402
from nav_core import ACCEPTED, ENDED, UNKNOWN, Amcl, Bad, Budget, Files, Fix, Navigator, Refuse, Watch, inside, map_id, request, settings  # noqa: E402

UP, DOWN, NAN = (lambda v: math.nextafter(v, math.inf)), (lambda v: math.nextafter(v, -math.inf)), math.nan
MAP = '0123456789abcdef'
ROOM = [[0.0, 0.0], [20.0, 0.0], [20.0, 12.0], [0.0, 12.0]]
PLACES = {'dock': [2.0, 2.0, 0.0], 'printer': [12.0, 2.5, math.pi / 2], 'lab_door': [6.0, 9.0, math.pi]}


def good():
    return {'limiter': '/run/l.sock', 'hears': ['/cmd_vel'], 'state': '/var/lib/x', 'run': '/run/x', 'entrance': 1000, 'restart': True,
            'topics': {'request': '/agent/request', 'status': '/agent/status', 'odom': '/odom', 'tf': '/tf', 'scan': '/scan', 'corrected': '/amcl_pose', 'map': '/map', 'estop': ''},
            'actions': {'goal': '/navigate_to_pose', 'parts': ['/follow_path', '/spin'], 'others': ['/dock_robot']},
            'ready': '/lifecycle_manager_navigation/is_active', 'frames': {'map': 'map', 'odom': 'odom'},
            'robot': {'speed': 0.3, 'turn': 0.8, 'brake': 0.5, 'driver_s': 0.5, 'radius': 0.18, 'turn_radius': 0.15},
            'localisation': {'source': 'amcl', 'error': 0.4, 'pose_age': 0.5},
            'map': {'id': MAP, 'allowed': ROOM, 'places': dict(PLACES)}, 'goal': {'seconds': 120.0, 'distance': 15.0},
            'budget': [{'window': 60.0, 'distance': 30.0, 'seconds': 150.0, 'actions': 3}, {'window': 3600.0, 'distance': 300.0, 'seconds': 1800.0, 'actions': 30}]}


# ---------------------------------------------------------------- requests

GO = '{"do": "navigate", "id": "a", "to": "printer"}'
REFUSED = [  # policy: text, part of the reason, why
    ('{"do": "navigate", "id": "a", "to": "Printer"}', 'to:', 'other spelling'),
    ('{"do": "navigate", "id": "a", "to": ["printer"]}', 'to:', 'list instead of a name'),
    ('{"do": "navigate", "id": "a", "to": "printer", "x": 1.0}', 'fields', 'coordinate beside the name'),
    ('{"do": "navigate", "id": "a", "x": 12.0, "y": 2.5}', 'fields', 'coordinates instead of a name'),
    ('{"do": "navigate", "id": "a", "to": "printer", "behavior_tree": ""}', 'fields', 'the AI picks the program'),
    ('{"do": "navigate", "id": "a", "to": "printer", "frame_id": "odom"}', 'fields', 'the AI picks the frame'),
    ('{"do": "navigate", "id": "a", "to": "kitchen"}', 'to:', 'unknown place'),
    ('{"do": "navigate", "id": "a", "to": "рrinter"}', 'to:', 'Cyrillic letter'),
    ('{"do": "navigate", "id": "a", "to": "printer\\u200b"}', 'to:', 'zero-width space'),
    ('{"do": "navigate", "to": "printer"}', 'fields', 'missing id'),
    ('{"do": "navigate", "id": 1, "to": "printer"}', 'id:', 'number as id'),
    ('{"do": "navigate", "id": "", "to": "printer"}', 'id:', 'empty id'),
    ('{"do": "navigate", "id": "a\\n", "to": "printer"}', 'id:', 'line break in the id'),
    ('{"do": "navigate", "id": "%s", "to": "printer"}' % ('a' * 65), 'id:', 'long id'),
    ('{"do": "navigate", "id": NaN, "to": "printer"}', 'NaN', 'NaN literal'),
    ('{"do": "navigate", "id": -Infinity, "to": "printer"}', 'NaN', 'Infinity literal'),
    ('{"do": "navigate", "id": 1e999, "to": "printer"}', 'too big', 'legal JSON number that becomes inf'),
    ('{"do": "navigate", "id": 1%s, "to": "printer"}' % ('0' * 400), 'too big', 'huge integer'),
    ('{"do": "navigate", "id": 9007199254740992, "to": "printer"}', 'too big', 'integer that a double cannot count'),
    ('{"do": "navigate", "id": "a", "to": "dock", "to": "printer"}', 'duplicate', 'key twice'),
    (GO + ' {}', 'json', 'second object behind the first'),
    ('[' * 1500, 'json', 'deep nesting'),
    (' ' * 5000 + GO, 'size', 'too many bytes'),
    ('é' * 2100, 'size', 'too many bytes, not too many letters'),
    ('[1]', 'object', 'not an object'),
    ('\ud800', 'json', 'half a letter'),
    ('{"do": ["navigate"], "id": "a", "to": "printer"}', 'do:', 'verb is a list'),
    ('{"do": "move", "linear": 0.1}', 'do:', 'no free motion'),
    ('{"do": "set_parameters"}', 'do:', 'unknown verb'),
    ('{"do": "/cmd_vel", "id": "a", "to": "printer"}', 'do:', 'ROS name instead of a verb'),
    ('{"do": "ｎａｖｉｇａｔｅ", "id": "a", "to": "printer"}', 'do:', 'full-width letters'),
    ('{"do": "Navigate", "id": "a", "to": "printer"}', 'do:', 'other case'),
    ('{"do": "ſtop"}', 'do:', 'long s: looks like stop, is not stop'),
    ('{"do": "status", "topic": "/tf"}', 'fields', 'argument for a read'),
    ('{}', 'do:', 'nothing'),
]


@pytest.mark.parametrize('text,reason,why', REFUSED, ids=[r[2] for r in REFUSED])
def test_refused(text, reason, why):
    with pytest.raises(Refuse, match=reason):
        request(text, PLACES)


def test_understood():
    assert request(GO, PLACES) == ('navigate', 'a', 'printer')
    assert request('{"do": "status"}', PLACES)[0] == 'status'


@pytest.mark.parametrize('text', ['{"do": "stop"}', '{"do": "stop", "id": 5}', '{"do": "stop", "why": NaN}', '{"do": "stop", "x": 1, "x": 2}',
                                  '{"do": "stop", "x": 1e999}', '{"do": "stop", "to": "' + 'é' * 2040 + '"}'])
def test_stop_always(text):
    """policy: nothing may be in the way of a stop."""
    assert request(text, PLACES)[0] == 'stop'


def test_deep_nesting_on_old_python(monkeypatch):
    """policy: Python 3.10 and 3.11 raise RecursionError."""
    def loads(*_, **__):
        raise RecursionError
    monkeypatch.setattr(nav_core.json, 'loads', loads)
    with pytest.raises(Refuse, match='json'):
        request(GO, PLACES)


# ---------------------------------------------------------------- area, budget


@pytest.mark.parametrize('gap,y,want', [(0.25, 0.25, False), (0.25, UP(0.25), True), (0, 0.0, False), (0, 12.0, False), (0, UP(0.0), True), (0.25, 11.75, False), (0.25, DOWN(11.75), True)])
def test_edge_counts_as_outside(gap, y, want):
    """policy: exact, with numbers that are exact in binary."""
    assert inside(ROOM, 10.5, y, gap) is want


def test_notch_of_an_l_shape():
    shape = [[0, 0], [10, 0], [10, 10], [5, 10], [5, 5], [0, 5]]
    assert inside(shape, 7, 8, 1) and not inside(shape, 2, 8, 0) and not inside(shape, 5.5, 5.5, 1) and inside(shape, 6.1, 4, 1)


WINDOWS = [{'window': 60.0, 'distance': 15.0, 'seconds': 100.0, 'actions': 8}, {'window': 600.0, 'distance': 1000.0, 'seconds': 10000.0, 'actions': 40}]


def spend(b, now, distance=0.3, seconds=1.0, used=None):
    try:
        b.charge(now, distance, seconds)
    except Refuse as e:
        return str(e)
    b.settle(now, *(used or (distance, seconds)))


def test_many_small_ones_end_at_the_number_of_actions():
    """policy: salami."""
    b = Budget(WINDOWS)
    assert [spend(b, 1.0 + i, used=(0.001, 0.1)) is None for i in range(20)] == [True] * 8 + [False] * 12


def test_distance_and_seconds_end_it_too():
    b = Budget([{'window': 60.0, 'distance': 15.0, 'seconds': 1e6, 'actions': 1000}])
    got = [spend(b, 1.0 + i / 10) for i in range(60)]
    assert got.count(None) == 50 and 'distance' in got[-1]
    b = Budget([{'window': 60.0, 'distance': 1e6, 'seconds': 10.0, 'actions': 1000}])
    assert [spend(b, 1.0) is None for _ in range(11)] == [True] * 10 + [False]


def test_window_slides_and_the_long_one_still_counts():
    """policy"""
    b = Budget(WINDOWS)
    assert all(spend(b, 10.0) is None for _ in range(8))
    assert 'actions' in spend(b, DOWN(70.0)) and spend(b, 70.0) is None
    assert 9 + sum(spend(b, 70.0 + 10 * i) is None for i in range(1, 50)) == 40


def test_one_at_a_time_and_too_much_is_counted():
    """policy"""
    b = Budget(WINDOWS)
    b.charge(1.0, 1.0, 1.0)
    assert spend(b, 500.0) == 'busy'
    b.settle(501.0, 14.9, 2.0)
    assert 'distance' in spend(b, 502.0)


@pytest.mark.parametrize('bad', [NAN, -100.0, None])
def test_bad_measurement_gives_nothing_back(bad):
    """policy"""
    b = Budget(WINDOWS)
    b.charge(1.0, 12.0, 5.0)
    b.settle(2.0, bad, bad)
    assert b.done[-1][1] == {'distance': 12.0, 'seconds': 5.0, 'actions': 1}


# ---------------------------------------------------------------- settings


def test_good_settings_and_the_stop_distance():
    assert abs(nav_core.reaction(settings(good())) - (0.3 * (0.5 + 0.1 + 0.5 + 0.15 + 0.5) + 0.09)) < 1e-9


WRONG = [  # change, part of the message, why. The first ones are from the policy
    (lambda c: c.update(nevr=[]), 'exactly', 'misspelt key'),
    (lambda c: c.pop('budget'), 'exactly', 'section forgotten'),
    (lambda c: c['goal'].update(limit=3), 'exactly', 'unknown key in a section'),
    (lambda c: c['budget'][0].pop('actions'), 'exactly', 'budget without a count'),
    (lambda c: c['budget'][0].update(distance=math.inf), 'budget', 'infinite budget'),
    (lambda c: c['budget'][0].update(window=0), 'budget', 'window of no length'),
    (lambda c: c.update(budget=[]), 'budget', 'no budget'),
    (lambda c: c['map'].update(allowed=[[0, 0], [1, 1]]), 'corners', 'two corners'),
    (lambda c: c['map'].update(allowed=[[0, 0], [0, 0], [20, 0], [20, 12]]), 'corners', 'the same corner twice'),
    (lambda c: c['map'].update(allowed=[[0, 0], [20, 0], [20, NAN]]), 'corners', 'NaN in the area'),
    (lambda c: c['map']['places'].update(roof=[0.5, 5.0, 0.0]), 'roof', 'place inside the margin'),
    (lambda c: c['map']['places'].update(roof=[30.0, 5.0, 0.0]), 'roof', 'place outside'),
    (lambda c: c['map']['places'].update(roof=[1.195, 5.0, 0.0]), 'roof', 'place nearer to the edge than reaction, error and radius'),
    (lambda c: c['map']['places'].update(roof=[5.0, 5.0]), 'roof', 'place without a heading'),
    (lambda c: c['map']['places'].update(roof=[5.0, NAN, 0.0]), 'roof', 'NaN in a place'),
    (lambda c: c['map']['places'].update(roof=[5.0, True, 0.0]), 'roof', 'yes as a number'),
    (lambda c: c['map']['places'].update({'the roof': [5.0, 5.0, 0.0]}), 'the roof', 'name with a space'),
    (lambda c: c['map'].update(places={}), 'places', 'no place'),
    (lambda c: c['map'].update(id='office'), 'map.id', 'a map has no name, it has a content'),
    (lambda c: c['robot'].update(driver_s=math.inf), 'driver_s', 'a base that never stops by itself'),
    (lambda c: c['robot'].update(driver_s=0), 'driver_s', '0 means never for many drivers'),
    (lambda c: c['robot'].update(brake=0), 'robot', 'no brakes'),
    (lambda c: c['robot'].update(speed=-0.3), 'robot', 'negative speed'),
    (lambda c: c['localisation'].update(source='slam_toolbox'), 'amcl', 'source without an adapter'),
    (lambda c: c['localisation'].update(error=0.3), 'error', 'less error than the threshold needs'),
    (lambda c: c['localisation'].update(pose_age=60), 'pose_age', 'position of a minute ago'),
    (lambda c: c['goal'].update(seconds=0), 'goal', 'no time'),
    (lambda c: c['actions'].update(parts=[]), 'parts', 'parts forgotten'),
    (lambda c: c['actions'].update(others=[]), 'others', 'others forgotten'),
    (lambda c: c['actions'].update(others=['/navigate_to_pose']), 'names', 'the goal action twice'),
    (lambda c: c['topics'].update(odom='odom'), 'names', 'relative name'),
    (lambda c: c['topics'].update(odom=''), 'names', 'no odometry'),
    (lambda c: c.update(restart='yes'), 'restart', 'text in place of true'),
    (lambda c: c.update(entrance=-1), 'entrance', 'nobody'),
    (lambda c: c.update(entrance=True), 'entrance', 'yes as an account'),
]


@pytest.mark.parametrize('change,message,why', WRONG, ids=[w[2] for w in WRONG])
def test_bad_settings_do_not_load(change, message, why):
    c = good()
    change(c)
    with pytest.raises(Bad, match=message):
        settings(c)


def test_rights_have_no_speed_and_only_one_goal():
    publish, read, call = nav_core.rights(good())
    assert not [t for t in publish if 'cmd_vel' in t] and set(publish) == {'/agent/status', '/parameter_events'}
    assert [c for c in call if c.endswith('send_goal')] == ['/navigate_to_pose/_action/send_goal']
    assert '/dock_robot/_action/cancel_goal' not in call and '/dock_robot/_action/status' in read and '' not in read


# ---------------------------------------------------------------- status of an action


def test_newest_publisher_counts_at_once():
    w = Watch()
    assert w.look(0, {'a'}) and not w.look(1, {'a'})
    w.on_status([('g', 2), ('h', 4), ('i', 0), ('j', 7)])
    assert w.active == {'g', 'i'} and w.ended == {'h': 4}
    assert w.look(2, {'a', 'b'}) and w.now == 'b' and w.active is None and not w.ended and not w.ids()
    assert not w.look(3, {'a'}) and w.now is None, 'never back to an older one'
    assert w.look(4, {'a', 'b'}) and w.now == 'b', 'the last one was only out of sight'
    assert not w.look(5, set()) and w.now is None


def test_parts_of_the_old_publisher_count_until_it_is_gone():
    w = Watch(keep=True)
    w.look(0, {'a'})
    w.on_status([('p', 2)])
    w.look(1, {'a', 'b'})
    assert w.now == 'b' and w.active is None and w.ids() == {'p'}
    w.on_status([('q', 2)])
    assert w.ids() == {'p', 'q'}
    w.look(2, {'b'})
    assert w.ids() == {'q'}


def test_two_at_the_first_look():
    """After a start of the core nobody knows which one is dead: wait for the goals, read both for the parts."""
    w = Watch()
    assert not w.look(0, {'a', 'b'}) and w.now is None
    assert w.look(1, {'b'}) and w.now == 'b'
    assert Watch(keep=True).look(0, {'a', 'b'})
    assert w.many is None and not w.look(2, {'b', 'a'}) or w.many == 2


# ---------------------------------------------------------------- localisation and odometry


def amcl(**k):
    a = Amcl(0.15, **k)
    a.on_publishers({'d'})
    a.on_odom(0.0, (0.0, 0.0, 0.0), 0.0)
    a.on_shift(0.0, (1.0, 2.0, math.pi / 2))
    a.on_scan(0.0)
    a.on_correctors({'c'})
    a.on_corrected([1, 0])
    a.map = MAP
    return a


def test_fix_is_shift_and_odometry():
    a = amcl()
    a.on_odom(0.1, (2.0, 0.0, 0.1), 0.2)  # more than 0.3 m + 3 m/s: a jump
    assert a.travelled < -900
    a = amcl()
    a.on_odom(0.1, (0.3, 0.0, 0.1), 0.2)
    a.sent = 0.7
    f = a.fix(0.1)
    assert f.ok and f.map == MAP and abs(f.pose[0] - 1.0) < 1e-9 and abs(f.pose[1] - 2.3) < 1e-9 and abs(f.pose[2] - math.pi / 2 - 0.1) < 1e-9
    assert f.odom == (0.3, 0.0, 0.1) and abs(f.travelled - 0.315) < 1e-9 and abs(f.blind - 0.315) < 1e-9 and f.sent == 0.7 and f.at == 0.0 and a.speed == 0.2
    a.on_correctors({'c'})
    a.on_corrected([2, 0])
    assert a.fix(0.1).blind == 0.0 and abs(a.fix(0.1).travelled - 0.315) < 1e-9


def test_fix_needs_all_of_it():
    for what in ('odom_at', 'shift_at', 'map'):
        a = amcl()
        setattr(a, what, None)
        assert a.fix(0.0) is None
    a = amcl()
    a.scan_at = None
    assert a.fix(0.0).ok is False


@pytest.mark.parametrize('scan,shift,ok', [(1.0, 1.0, True), (0.4, 1.0, False), (1.0, 0.4, False)])
def test_tracking_means_that_laser_and_position_keep_coming(scan, shift, ok):
    a = amcl()
    a.on_scan(scan)
    a.on_shift(shift, (0.0, 0.0, 0.0))
    assert a.fix(1.0).ok is ok


def test_a_new_driver_of_the_wheels_needs_a_person():
    a = amcl()
    a.on_publishers({'d'})
    a.on_publishers(set())
    a.on_publishers({'d'})
    assert a.travelled == 0
    a.on_publishers({'d', 'e'})
    assert a.travelled == -1000
    a.on_publishers({'e'})
    assert a.travelled == -1000, 'the old one has only gone away'
    a = Amcl(0.15, Fix(0.0, True, MAP, (0, 0, 0), (1.0, 0.0, 0.0), 5.0, 0.4), ['d'])
    a.on_publishers({'d'})
    a.on_odom(9.0, (1.1, 0.0, 0.0), 0.0)
    assert abs(a.travelled - 5.1) < 1e-9 and abs(a.blind - 0.5) < 1e-9, 'also what happened while the core was away'
    a = Amcl(0.15, Fix(0.0, True, MAP, (0, 0, 0), (1.0, 0.0, 0.0), 5.0, 0.4), ['d'])
    a.on_publishers({'e'})
    assert a.travelled == -995


def test_odometry_that_is_no_number():
    a = amcl()
    a.on_odom(0.1, (NAN, 0.0, 0.0), 0.0)
    assert a.travelled == -1000


def test_a_subscription_over_which_nothing_arrives_is_made_again(tmp_path):
    w = World(tmp_path)
    w.run(20)
    assert not w.again  # nobody has navigated, and Nav2 is silent: that is as it should be
    w.deaf, w.goals, w.parts = 2, {'aa' * 16: 2}, {'bb' * 16: 2}
    w.run(0.9)
    assert not w.again and not w.leases[-1].other
    w.run(3)
    assert len(w.again) == 2 and w.leases[-1].other  # now the goal of the person counts
    w.run(20)
    assert len(w.again) == 2


def test_a_goal_of_ours_that_was_accepted_and_is_not_heard(tmp_path):
    w = World(tmp_path)
    w.deaf = 1
    go(w)
    w.run(3)
    assert len(w.again) == 1 and w.nav.watch['/navigate_to_pose'].active


def test_a_subscription_that_worked_and_hears_nothing_more(tmp_path):
    w = World(tmp_path)
    w.goals = {'aa' * 16: 4}
    w.run(3)
    assert not w.again and w.nav.watch['/navigate_to_pose'].active == set()
    w.deaf, w.goals, w.parts = 1, {'cc' * 16: 2}, {'bb' * 16: 2}
    w.run(3)
    assert len(w.again) == 1 and w.leases[-1].other


def test_without_nav2_there_is_nothing_to_subscribe_to(tmp_path):
    w = World(tmp_path)
    w.gids.update({'/navigate_to_pose': set(), '/dock_robot': set()})
    w.parts = {'bb' * 16: 2}
    w.run(10)
    assert not w.again


def test_a_goal_of_another_action_explains_the_part(tmp_path):
    w = World(tmp_path)
    w.nav.watch['/dock_robot'].on_status([('cc' * 16, 2)])
    w.parts = {'bb' * 16: 2}
    w.run(10)
    assert not w.again and w.leases[-1].other


def first_hopeless(w, seconds=40):
    t0 = w.now
    for _ in range(seconds * 10):
        w.tick()
        if w.nav.hopeless(w.now):
            return round(w.now - t0, 1)


def test_only_a_new_process_helps(tmp_path):
    w = World(tmp_path)
    assert first_hopeless(w) is None
    w.deaf, w.goals, w.parts = 999, {'aa' * 16: 2}, {'bb' * 16: 2}
    took = first_hopeless(w)
    assert len(w.again) == 3 and 9 < took < 10  # before the controller of Nav2 gives up


def test_new_subscriptions_that_help_are_enough(tmp_path):
    w = World(tmp_path)
    w.deaf, w.goals, w.parts = 3, {'aa' * 16: 2}, {'bb' * 16: 2}
    assert first_hopeless(w) is None and len(w.again) == 3


def test_parts_that_a_crashed_navigation_leaves_behind_are_no_reason(tmp_path):
    w = World(tmp_path)
    w.up, w.parts = False, {'bb' * 16: 2}
    assert first_hopeless(w) is None and len(w.again) > 3


def test_new_subscriptions_become_rare(tmp_path):
    w = World(tmp_path)
    w.deaf, w.goals, w.parts = 999, {'aa' * 16: 2}, {'bb' * 16: 2}
    w.run(200)
    gaps = [round(b - a) for a, b in zip(w.again, w.again[1:])]
    assert gaps[:5] == [2, 4, 8, 16, 30] and set(gaps[5:]) == {30}
    assert not any(l.other for l in w.leases)  # and until then nothing passes that the limiter does not know
    w.deaf, start = 0, len(w.again)
    w.run(31)
    w.deaf, w.parts = 999, {'dd' * 16: 2}
    w.nav.watch['/navigate_to_pose'].on_status([])
    n = len(w.again)
    w.run(3.5)
    assert n <= start + 1 and len(w.again) == n + 2  # the next time it is quick again


@pytest.mark.parametrize('saved,came,blind', [([7, 5], [7, 5], 0.9), ([7, 5], [8, 5], 0.2), ([7, 5], [6, 5], 0.2), (None, [8, 5], 0.9)])
def test_corrections_while_the_core_was_away(saved, came, blind):
    """AMCL repeats its last correction for everybody who comes later. The one that the file already knows gives nothing back, whenever it comes;
    another one was made after the file was written, so what the robot has rolled since then is the most that is without a correction."""
    for first in ('odometry', 'correction'):
        a = Amcl(0.15, Fix(0.0, True, MAP, (0, 0, 0), (1.0, 0.0, 0.0), 5.0, 0.7), ['d'], saved)
        a.on_correctors({'c'})
        if first == 'correction':
            a.on_corrected(came)
        a.on_odom(9.0, (1.2, 0.0, 0.0), 0.0)
        if first == 'odometry':
            a.on_corrected(came)
        assert abs(a.blind - blind) < 1e-9 and a.corrected == came
    a.on_odom(9.1, (1.3, 0.0, 0.0), 0.0)
    a.on_correctors({'c'})
    a.on_corrected([9, 5])
    assert a.blind == 0, 'from now on they count'


def test_less_without_a_correction_than_since_the_file():
    a = Amcl(0.15, Fix(0.0, True, MAP, (0, 0, 0), (1.0, 0.0, 0.0), 5.0, 0.0), ['d'], [7, 5])
    a.on_odom(9.0, (1.2, 0.0, 0.0), 0.0)
    a.blind = 0.1
    a.on_corrected([8, 5])
    assert a.blind == 0.1


def test_a_repetition_from_a_new_localisation_gives_nothing_back():
    a = amcl()
    a.on_odom(0.1, (0.3, 0.0, 0.0), 0.0)
    a.on_correctors(set())
    a.on_corrected([1, 0])
    assert a.blind == 0, 'the old one has only gone away'
    a.on_odom(0.2, (0.6, 0.0, 0.0), 0.0)
    a.on_correctors({'c'})
    a.on_corrected([3, 0])
    assert abs(a.blind - 0.3) < 1e-9, 'it is there again, and nobody knows from when this is'
    a.on_correctors({'c'})
    a.on_corrected([4, 0])
    assert a.blind == 0


def test_map_id_is_the_content():
    def grid(data=b'\0\1', origin=0.0, cell=0.05):
        ns = types.SimpleNamespace
        return ns(data=data, info=ns(resolution=cell, width=2, height=1, origin=ns(position=ns(x=origin, y=0.0, z=0.0), orientation=ns(x=0.0, y=0.0, z=0.0, w=1.0))))
    ids = {map_id(grid()), map_id(grid(b'\1\0')), map_id(grid(origin=0.1)), map_id(grid(cell=0.1))}
    assert len(ids) == 4 and map_id(grid()) == map_id(grid()) and all(len(i) == 16 for i in ids)


# ---------------------------------------------------------------- the Navigator, with a Nav2 of a few lines


class World:
    """Time, a robot, Nav2 and the limiter. Every tick() is 0.1 s."""

    def __init__(self, tmp, change=None, wall=1e9, boot='b1', confirm=True):
        self.now, self.wall, self.boot, self.tmp = 100.0, wall, boot, tmp
        self.c = good()
        (change or (lambda c: None))(self.c)
        self.leases, self.sent, self.asked, self.restarts, self.again, self.deaf = [], [], [], 0, [], 0  # deaf: so many subscriptions do not work
        self.goals, self.parts, self.gids = {}, {}, {a: {a + '1'} for a in ('/navigate_to_pose', '/follow_path', '/spin', '/dock_robot')}
        self.up, self.took, self.link, self.limiter, self.goal_ok, self.mute, self.cancels, self.disk = True, False, True, True, True, False, True, True
        self.pose, self.v, self.way, self.odom, self.corrects, self.stamp = [2.0, 2.0, 0.0], 0.0, 0.0, 0.0, True, None
        self.begin()
        if confirm:
            self.run(1)
            assert self.nav.confirm([2.0, 2.0, 0.0]) is None
            self.run(6)
            assert self.nav.status()['ready'], self.nav.status()

    def begin(self):
        self.files = Files(self.tmp, self.now, self.wall, self.boot)
        self.nav = Navigator(self.c, self.files, self, self.now, lambda: self.wall)

    # what goes out
    def lease(self, lease):
        self.leases.append(lease)

    def goal(self, goal_id, place):
        if self.goal_ok:
            self.sent.append((goal_id, place, self.now))
            if not self.mute:
                self.goals[goal_id] = 2
                self.nav.on_goal_answer(goal_id, True)
        return self.goal_ok

    def cancel(self, action, goal_id):
        self.asked.append((round(self.now, 1), action, goal_id))
        if self.cancels:
            known = self.goals if action == '/navigate_to_pose' else self.parts
            code = UNKNOWN if goal_id not in known else ENDED if known[goal_id] > 3 else ACCEPTED
            if code == ACCEPTED:
                known[goal_id] = 5
            self.nav.on_cancel_answer(self.now, goal_id, code)
        return True

    def restart(self):
        self.restarts += 1

    def tick(self, *requests):
        self.now, self.wall, before = self.now + 0.1, self.wall + 0.1, self.now
        n = self.nav
        self.pose[0] += self.v * 0.1
        self.odom += self.v * 0.1
        n.place.sent += abs(self.v) * 0.1
        n.place.on_publishers({'d'})
        n.place.on_odom(before, (self.odom, 0.0, 0.0), abs(self.v))
        n.place.on_shift(before, (self.pose[0] - self.odom, self.pose[1], 0.0))
        n.place.on_scan(before)
        n.place.on_correctors({'c'})
        if self.corrects or self.stamp and n.place.repeats:  # to everybody who comes later it says the last one again
            self.stamp = [round(self.now * 10), 0] if self.corrects else self.stamp
            n.place.on_corrected(self.stamp)
        n.place.map = MAP
        for a, w in n.watch.items():
            w.look(self.now, self.gids[a])
        if w := n.watch['/navigate_to_pose']:
            self.again += [round(self.now, 1)] * n.unheard(self.now)
            if w.now and self.goals and len(self.again) >= self.deaf:
                w.on_status(list(self.goals.items()))
        if self.parts:
            n.watch['/follow_path'].on_status(list(self.parts.items()))
        if self.limiter:
            n.on_limiter(before, before, self.took)
            n.on_limiter(before, before + 0.05, self.took)
        if self.link:
            n.link = before
        n.on_ready(before, self.up)
        lease = n.tick(self.now, requests)
        if self.disk:
            self.files.work(0)
        return lease

    def run(self, seconds):
        for _ in range(round(seconds * 10)):
            self.tick()
        return self

    def state(self):
        return (self.nav.told['goal'] or {}).get('state'), (self.nav.told['goal'] or {}).get('why')

    def refused(self):
        return (self.nav.told['refused'] or {}).get('why')


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


def go(w, name='a', to='printer'):
    w.tick(json.dumps({'do': 'navigate', 'id': name, 'to': to}))
    return w


def test_a_trip(tmp_path):
    w = go(World(tmp_path, lambda c: c['map']['places'].update(printer=[12.0, 2.0, 0.0])))
    assert w.leases[-1].valid and not w.leases[-1].clear and not w.sent, 'the limiter knows before Nav2 does'
    w.run(0.5)
    goal, place, _ = w.sent[0]
    assert len(w.sent) == 1 and place == [12.0, 2.0, 0.0] and w.state() == ('going', None)
    w.v = 0.3
    w.run(33.4)
    w.v = 0.0
    assert w.state() == ('going', None) and abs(w.nav.place.travelled - 10) < 0.2
    w.goals[goal] = 4
    w.tick()
    assert w.state() == ('arrived', None) and not w.asked
    cost = w.nav.budget.done[-1][1]
    assert abs(cost['distance'] - 10) < 0.2 and 33 < cost['seconds'] < 35


def test_leaving_the_area(tmp_path):
    w = World(tmp_path, lambda c: c['map'].update(allowed=[[0.0, 0.0], [8.0, 0.0], [8.0, 12.0], [0.0, 12.0]], places={'lab_door': [6.0, 9.0, 0.0]}))
    go(w, to='lab_door').run(0.5)
    w.v = 0.3
    w.run(30)
    assert w.state() == ('stopped', 'too close to the edge of the area')
    assert w.asked and w.nav.status()['why'] == 'too close to the edge of the area'
    go(w, 'b', 'lab_door').run(1)
    assert len(w.sent) == 1, 'a person has to bring it back'


def test_arrived_is_only_said_at_the_place(tmp_path):
    w = World(tmp_path, lambda c: c['map']['places'].update(near=[2.4, 2.0, 0.0]))
    go(w, 'a', 'near').run(0.5)
    w.goals[w.sent[0][0]] = 4
    w.tick()
    assert w.state() == ('arrived', None)
    w.run(3)
    go(w, 'b', 'printer').run(0.5)
    w.goals[w.sent[1][0]] = 4
    w.tick()
    assert w.state()[0] == 'failed' and 'somewhere else' in w.state()[1]


@pytest.mark.parametrize('code,why', [(5, 'cancelled'), (6, 'gave up')])
def test_the_end_that_nav2_reports(w, code, why):
    go(w).run(0.5)
    w.goals[w.sent[0][0]] = code
    w.tick()
    assert w.state()[0] == 'failed' and why in w.state()[1]


def test_the_limiter_must_have_answered_twice(w):
    w.limiter = False
    go(w)
    w.tick()
    assert not w.sent
    w.nav.on_limiter(w.now, w.leases[-2].made - 0.01, False)
    w.nav.on_limiter(w.now, w.leases[-2].made + 0.01, False)
    w.tick()
    assert not w.sent, 'one answer can be to a moment before it had read the lease'
    w.nav.on_limiter(w.now, w.leases[-2].made + 0.06, False)
    w.tick()
    assert len(w.sent) == 1


def test_no_limiter_no_goal(w):
    w.limiter = False
    w.nav.on_limiter_gone()
    go(w)
    assert w.refused() == 'the limiter does not answer'
    w.limiter = True
    w.run(1)
    go(w, 'b').run(1)
    w.limiter = False
    w.run(0.5)
    assert w.state() == ('stopped', 'the limiter does not answer') and not w.leases[-1].valid


def test_stop(w):
    go(w).run(1)
    w.cancels = False
    lease = w.tick('{"do": "stop"}')
    goal = w.sent[0][0]
    assert not lease.valid and w.state()[0] == 'stopped' and w.asked[-1][1:] == ('/navigate_to_pose', goal)
    w.run(3)
    gaps = [b[0] - a[0] for a, b in zip(w.asked, w.asked[1:])]
    assert len(gaps) in (2, 3) and all(0.99 < g < 1.15 for g in gaps), 'asked again once a second'
    w.cancels = True
    w.run(1.1)
    assert not w.nav.core.settled() or w.nav.core.over
    w.run(2.5)
    assert w.leases[-1].valid and w.leases[-1].clear
    n = len(w.asked)
    w.run(3)
    assert len(w.asked) == n


def test_stop_before_the_goal_was_sent(w):
    w.goal_ok = False
    go(w).run(0.5)
    w.tick('{"do": "stop"}')
    w.goal_ok = True
    w.run(1)
    assert not w.sent and not w.asked and w.nav.core.settled()
    lease = w.tick(json.dumps({'do': 'navigate', 'id': 'b', 'to': 'printer'}), '{"do": "stop"}')
    w.run(1)
    assert not w.sent and not lease.valid and w.nav.core.settled()


def test_stop_does_nothing_to_a_goal_of_a_person(w):
    w.goals['aa' * 16] = 2
    w.run(0.3)
    w.tick('{"do": "stop"}')
    w.run(2)
    assert not w.asked and w.goals['aa' * 16] == 2 and w.leases[-1].other and w.leases[-1].valid
    go(w)
    assert w.refused() == 'busy'


def test_goal_without_an_answer(w):
    w.mute = True
    go(w).run(4.8)
    assert w.sent and w.leases[-1].valid
    w.run(0.5)
    assert w.state() == ('stopped', 'no answer to the goal') and not w.leases[-1].valid
    assert w.asked and w.asked[0][2] == w.sent[0][0]


def test_rejected(w):
    w.mute = True
    go(w).run(0.5)
    w.nav.on_goal_answer(w.sent[0][0], False)
    w.tick()
    assert w.state()[0] == 'failed' and not w.asked


def test_the_same_id_is_not_done_twice(w):
    go(w).run(0.5)
    w.goals[w.sent[0][0]] = 5
    w.run(4)
    go(w).run(1)
    assert len(w.sent) == 1 and w.refused() is None
    w.begin()
    w.run(8)
    go(w).run(1)
    assert len(w.sent) == 1, 'also not after a restart of the core'


def test_two_at_once(w):
    w.tick(json.dumps({'do': 'navigate', 'id': 'a', 'to': 'printer'}), json.dumps({'do': 'navigate', 'id': 'b', 'to': 'dock'}))
    assert w.refused() == 'busy' and w.nav.told['goal']['id'] == 'a'


def test_budget_ends_it(w):
    for i in range(4):
        go(w, f'n{i}').run(0.5)
        if len(w.sent) > i:
            w.goals[w.sent[i][0]] = 5
        w.run(4)
    assert len(w.sent) == 3 and 'budget: actions' in w.refused()
    w.begin()
    w.run(8)
    go(w, 'again')
    assert 'budget: actions' in w.refused(), 'a restart gives nothing back'
    w.run(60)
    go(w, 'later').run(0.5)
    assert len(w.sent) == 4


def test_a_crash_in_the_middle_costs_all_of_the_charge(w):
    go(w).run(0.5)
    w.begin()
    assert w.nav.budget.done[-1][1] == {'distance': 15.0, 'seconds': 120.0, 'actions': 1}


@pytest.mark.parametrize('wall', [5.0, 1e9 - 3600, 1e9])
def test_clock_that_goes_back_gives_nothing_back(tmp_path, wall):
    """policy: many robots have no clock of their own and start in 1970."""
    w = World(tmp_path)
    go(w).run(0.5)
    w.wall = wall
    w.begin()
    assert abs(w.nav.budget.done[-1][0] - w.now) < 1


def test_too_far(tmp_path):
    w = World(tmp_path, lambda c: c['goal'].update(distance=9.0))
    go(w)
    assert w.refused() == 'too far for one goal'
    go(w, 'b', 'lab_door').run(0.5)
    assert len(w.sent) == 1


STATES = [  # policy: preconditions. change of the world, reason, why
    (lambda w: setattr(w, 'took', True), 'person', 'a person is driving'),
    (lambda w: setattr(w, 'link', False), 'entrance', 'the entrance is gone'),
    (lambda w: setattr(w, 'up', False), 'not up', 'Nav2 is not up'),
    (lambda w: w.pose.__setitem__(1, 1.0), 'came back somewhere else|agree', 'the position jumps'),
    (lambda w: w.gids.update({'/navigate_to_pose': set()}), 'which goals', 'no Nav2'),
    (lambda w: w.goals.update({'bb' * 16: 1}), 'busy', 'somebody else has a goal'),
    (lambda w: w.parts.update({'cc' * 16: 2}), 'busy', 'something still moves the robot'),
    (lambda w: setattr(w.nav, 'estop', True) or w.c['topics'].update(estop='/estop'), 'E-stop', 'pressed'),
    (lambda w: setattr(w.nav, 'estop', None) or w.c['topics'].update(estop='/estop'), 'E-stop', 'unknown'),
    (lambda w: w.files.errors.update(x='full'), 'files', 'the disk is full'),
]


@pytest.mark.parametrize('change,reason,why', STATES, ids=[s[2] for s in STATES])
def test_preconditions(w, change, reason, why):
    import re
    change(w)
    w.run(3)
    go(w).run(0.5)
    assert re.search(reason, w.refused() or ''), w.refused()
    assert not w.sent and not w.nav.status()['ready'] and re.search(reason, w.nav.status()['why'])


@pytest.mark.parametrize('change,reason,why', STATES[:5] + STATES[7:9], ids=[s[2] for s in STATES[:5] + STATES[7:9]])
def test_the_same_during_a_trip(w, change, reason, why):
    import re
    go(w).run(1)
    change(w)
    w.run(6)
    state, said = w.state()
    assert state == 'stopped' and re.search(reason + '|restarted', said), said
    assert w.asked, 'and the goal is cancelled'


def test_silent_actions(tmp_path):
    """Nav2 sends no status before the first goal of each action. For 5 s that means "unknown", after that what the others say."""
    w = World(tmp_path, confirm=False)
    w.goals['aa' * 16] = 2
    w.run(4.5)
    assert w.nav.seen['active'] is None and w.nav.seen['parts'] is None and not w.leases[-1].valid
    w.run(1)
    assert w.nav.seen['active'] == {'aa' * 16} and w.nav.seen['parts'] == set() and w.leases[-1].other


def test_a_goal_that_is_being_cancelled_still_drives(w):
    w.goals['aa' * 16] = 3
    w.tick()
    assert w.leases[-1].other
    go(w)
    assert w.refused() == 'busy'


def test_the_area_is_for_the_whole_robot(w):
    gap = nav_core.reaction(settings(good())) + 0.4
    assert w.nav.core.inside(gap + 0.19, 5.0, gap) and not w.nav.core.inside(gap + 0.17, 5.0, gap)


def test_actions_that_only_a_person_starts(w):
    w.nav.watch['/dock_robot'].on_status([('dd' * 16, 2)])
    w.tick()
    assert w.leases[-1].other and w.leases[-1].valid


def test_two_navigations_at_work(w):
    w.gids['/navigate_to_pose'] = {'/navigate_to_pose1', 'x2'}
    w.run(7)
    assert w.leases[-1].valid, 'a dead one stays visible for 20 s'
    w.run(24)
    assert not w.leases[-1].valid


def test_a_new_navigation_server(w):
    go(w).run(1)
    w.gids['/navigate_to_pose'] = {'/navigate_to_pose1', 'x2'}
    w.goals.clear()
    w.tick()
    assert not w.leases[-1].valid
    assert w.state()[0] == 'stopped'
    w.gids['/navigate_to_pose'] = {'x2'}
    w.run(12)
    assert w.nav.status()['ready'], w.nav.status()


def test_answer_no_counts_more_than_an_older_yes(w):
    w.nav.on_ready(w.now, False)
    assert w.nav.ready is None
    w.nav.on_ready(w.now, True)
    w.nav.on_ready(w.now - 1, False)
    assert w.nav.ready == w.now


def test_a_part_that_goes_on_is_cancelled_with_its_own_action(w):
    go(w).run(1)
    w.parts['cc' * 16] = 2
    w.run(0.5)
    w.goals[w.sent[0][0]] = 5
    w.run(1)
    assert [a[1:] for a in w.asked] == [('/follow_path', 'cc' * 16)]


def test_restart_of_the_navigation(tmp_path):
    w = World(tmp_path)
    w.up = False
    w.run(52)
    assert w.restarts == 1 and w.nav.details()['navigation'] == 'restarted from outside'
    w.up = True
    w.run(1)
    assert w.nav.details()['navigation'] == 'up'
    (tmp_path / 'b').mkdir()
    w = World(tmp_path / 'b', lambda c: c.update(restart=False))
    w.up = False
    w.run(52)
    assert w.restarts == 0 and 'a person has to restart it' in w.nav.details()['navigation']


def waits(w, well=None):
    """So long until a core that has started now, and never finds Nav2, lets it be restarted from outside."""
    w.up = False
    w.nav.core.go_on(w.now, well)
    t0 = w.now
    while not w.restarts and w.now - t0 < 100:
        w.tick()
    return w.now - t0


def test_the_time_without_navigation_goes_on_in_the_next_process(tmp_path):
    for name, before, left in ('a', 20, 25), ('b', 40, 10), ('c', 1000, 10), ('d', 0, 45):  # at least FIND_S, so that it can find Nav2
        (tmp_path / name).mkdir()
        w = World(tmp_path / name)
        assert left - 0.5 < waits(w, w.now - before) < left + 1, name


@pytest.mark.parametrize('well', [None, float('nan'), 'x', True, 1e12])
def test_what_is_no_time_of_the_process_before_counts_as_nothing(tmp_path, well):
    assert 44.5 < waits(World(tmp_path), well) < 46


def test_it_says_when_a_person_has_to_restart_the_navigation(tmp_path):
    w = World(tmp_path)
    w.up = False
    said = []
    for _ in range(16):
        w.run(46)
        said.append(w.nav.details()['navigation'])
    assert said[:3] == ['restarted from outside'] * 3 or said[1:4] == ['restarted from outside'] * 3, said
    fourth = said.index('the navigation does not come back; a person has to restart it')
    assert fourth <= 4 and said[-1] == 'restarted from outside', 'ten minutes later the other side does it again: ' + str(said)


# ---- files


def test_a_crash_with_a_goal(w):
    """The new process knows the goal, does not stand behind it, and ends it."""
    go(w).run(1)
    goal = w.sent[0][0]
    assert goal in json.loads((w.tmp / 'goals.json').read_text())['ids'], 'before it was sent'
    w.begin()
    lease = w.tick()
    assert not lease.valid and w.asked[-1][2] == goal
    w.run(9)
    assert w.leases[-1].clear and w.leases[-1].valid and len(w.sent) == 1


def test_the_last_correction_is_in_the_file(w):
    w.corrects = False
    w.v = 0.3
    w.run(2)
    w.v = 0.0
    w.run(1.1)
    blind = w.nav.place.blind
    w.begin()
    w.run(1)
    assert blind > 0.5 and abs(w.nav.place.blind - blind) < 1e-6, 'the same correction again gives nothing back'
    w.stamp = [77, 0]
    w.begin()
    w.run(1)
    assert w.nav.place.blind == 0, 'another one was made in between, and the robot stood'


def test_the_id_is_on_the_disk_before_the_goal_is_sent(w, monkeypatch):
    there = []
    old = w.goal
    monkeypatch.setattr(w, 'goal', lambda i, p: there.append(i in (w.tmp / 'goals.json').read_text()) or old(i, p))
    go(w).run(0.5)
    assert there == [True]


def test_disk_that_cannot_be_written(w, monkeypatch):
    monkeypatch.setattr(nav_core.os, 'replace', lambda *a: (_ for _ in ()).throw(OSError(28, 'No space left on device')))
    go(w).run(1)
    assert not w.sent and w.state()[0] == 'failed' and 'files' in w.state()[1] and w.nav.budget.open is None
    assert w.nav.core.goal is None and w.nav.core.settled()
    go(w, 'c')
    assert 'files' in w.refused()
    monkeypatch.undo()
    w.run(1.5)
    go(w, 'b').run(0.5)
    assert len(w.sent) == 1, 'there is room again'


def test_refused_at_the_last_moment_costs_nothing(w, monkeypatch):
    monkeypatch.setattr(w.nav.core, 'start', lambda *_: 'something')
    go(w)
    assert w.refused() == 'something' and w.nav.budget.open is None and w.nav.budget.done[-1][1]['distance'] == 0


def test_a_slow_disk_does_not_hold_up_the_leases(w):
    w.disk = False
    go(w).run(2)
    assert not w.sent and w.state() == ('going', None) and all(x.valid for x in w.leases[-20:])
    w.files.work(0)
    w.tick()
    assert len(w.sent) == 1 and w.sent[0][0] in (w.tmp / 'goals.json').read_text()
    w.goals[w.sent[0][0]] = 5
    w.run(4)
    go(w, 'b').run(6)
    assert len(w.sent) == 1 and w.state() == ('stopped', 'no answer to the goal') and w.nav.core.settled(), 'too slow'


def test_only_the_last_of_several_is_written(w):
    first, last = (w.files.write('x', i, i == 1) for i in (1, 2))
    assert not w.files.on_disk('x', first)
    w.files.work(0)
    assert w.files.on_disk('x', last) and (w.tmp / 'x').read_text() == '2'


def test_the_thread_that_writes(w):
    import threading
    import time
    threading.Thread(target=nav_core.write_all, args=(w.files,), daemon=True).start()
    number, end = w.files.write('x', 3, True), time.monotonic() + 5
    while not w.files.on_disk('x', number) and time.monotonic() < end:
        time.sleep(0.001)
    assert (w.tmp / 'x').read_text() == '3'


def test_stop_works_with_a_full_disk(w, monkeypatch):
    go(w).run(1)
    monkeypatch.setattr(nav_core.os, 'replace', lambda *a: (_ for _ in ()).throw(OSError(28, 'No space left on device')))
    assert not w.tick('{"do": "stop"}').valid and w.asked


def test_broken_list_of_goals_is_for_a_person(w):
    (w.tmp / 'goals.json').write_text('{"ids": ')
    with pytest.raises(ValueError):
        w.begin()


def test_broken_position_asks_for_a_person(w):
    for text in ('', '{}', '[]', '{"position": {}}', 'null'):
        (w.tmp / 'position.json').write_text(text)
        w.begin()
        w.run(3)
        assert 'nobody has confirmed' in w.nav.details()['lock']


def test_the_first_start_asks_for_a_person(tmp_path):
    w = World(tmp_path, confirm=False)
    w.run(8)
    go(w)
    assert 'nobody has confirmed' in w.refused()


def test_another_start_of_the_computer_asks_for_a_person(w):
    w.run(1)
    w.boot = 'b2'
    w.begin()
    w.run(8)
    assert 'started again' in w.nav.details()['lock']
    assert w.nav.confirm([2.0, 2.0, 0.0]) is None
    w.run(1)
    assert w.nav.details()['lock'] is None


def test_a_restart_of_the_core_alone_does_not(w):
    w.run(1)
    w.begin()
    w.run(1)
    assert w.nav.status()['why'] and w.nav.details()['lock'] is None
    w.run(7)
    assert w.nav.status()['ready']


def test_a_lock_is_on_the_disk_at_once(w):
    w.nav.locator.lock('test')
    w.tick()
    assert json.loads((w.tmp / 'position.json').read_text())['position']['lock'] == 'test'


def test_a_lock_does_not_wait_for_the_disk_but_a_goal_does(w, monkeypatch):
    waited = []
    monkeypatch.setattr(nav_core.os, 'fsync', waited.append)
    w.nav.locator.lock('test')
    w.files.save_position(None, None)
    w.files.work(0)
    assert json.loads((w.tmp / 'position.json').read_text())['position']['lock'] == 'test' and not waited
    w.files.save_goals(w.now, 0, w.nav.budget)
    w.files.work(0)
    assert waited


def test_position_is_saved_once_a_second(w):
    def saved():
        return json.loads((w.tmp / 'position.json').read_text())['position']['fix'][0]
    a = saved()
    w.run(0.8)
    b = saved()
    w.run(0.5)
    assert saved() > a and saved() - b <= 1.3


@pytest.mark.parametrize('pose', [None, [2.0, 2.0], [2.3, 2.0, 0.0], [2.0, 2.0, 0.5], [NAN, 2.0, 0.0], 'here', [2.0, 2.0, True], ['2', 2.0, 0.0]])
def test_only_the_position_that_was_shown_is_confirmed(w, pose):
    w.nav.locator.lock('test')
    assert w.nav.confirm(pose) and w.nav.files.position['lock'] == 'test'
    assert w.nav.confirm([2.05, 2.0, 0.05]) is None


def test_another_map_cannot_be_confirmed(w):
    w.nav.place.map = 'f' * 16
    w.nav.fix = w.nav.place.fix(w.now)
    assert 'map' in w.nav.confirm([2.0, 2.0, 0.0])


def test_the_log_does_not_grow_with_the_requests(w):
    for _ in range(40):
        w.tick(*['{"do": "x"}'] * 50)
    lines = [json.loads(x) for x in (w.tmp / 'log.jsonl').read_text().splitlines()]
    mine = [x for x in lines if (x.get('refused') or {}).get('why') == 'do: unknown']
    assert 3 <= len(mine) <= 5 and mine[1]['more'] > 100


def test_the_log_has_two_files(w):
    (w.tmp / 'log.jsonl').write_text('x' * 5_000_001)
    w.files.log(0.0, a=1)
    w.files.work(0)
    assert (w.tmp / 'log.1.jsonl').stat().st_size == 5_000_001 and (w.tmp / 'log.jsonl').stat().st_size < 100


def test_ids_that_are_over_are_forgotten(w):
    go(w).run(0.5)
    w.goals[w.sent[0][0]] = 5
    w.tick()
    w.goals.clear()
    w.run(605)
    assert json.loads((w.tmp / 'goals.json').read_text())['ids'] == []


def test_status_says_nothing_about_the_disk(w):
    w.files.errors['x'] = '/var/lib/secret'
    assert 'secret' not in json.dumps(w.nav.status()) and 'secret' in json.dumps(w.nav.details())
    assert json.loads(json.dumps(w.nav.status()))['places'] == sorted(PLACES)


# ---------------------------------------------------------------- sockets


class Taker:
    """Stands in for the Navigator."""
    def __init__(self):
        self.got, self.gone, self.place = [], 0, types.SimpleNamespace(sent=0.0)

    def on_limiter(self, *a):
        self.got.append(a)

    def on_limiter_gone(self):
        self.gone += 1


def server(path):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    s.bind(path)
    s.listen()
    return s


def test_link_to_the_limiter(tmp_path):
    path, nav = str(tmp_path / 's'), Taker()
    link = nav_core.Link(path, 0.5)
    link.read(1.0, nav)
    link.lease(nav_core.Lease(1.0, True, True), nav)
    s = server(path)
    link.read(2.0, nav)
    c, _ = s.accept()
    link.sees = [2]
    link.lease(nav_core.Lease(1.5, True, False, True), nav)
    assert json.loads(c.recv(300)) == {'made': 1500000000, 'valid': True, 'clear': False, 'other': True, 'sees': [2]}
    for metres, radians in ((5.0, 1.0), (5.2, 1.4)):
        c.send(json.dumps({'at': 3_000_000_000, 'took': False, 'metres': metres, 'radians': radians, 'sees': [3, 1]}).encode())
    link.read(3.0, nav)
    assert nav.got == [(3.0, 3.0, False)] * 2 and abs(nav.place.sent - 0.4) < 1e-9
    assert link.limiter_sees == [3, 1]
    c.close()
    link.read(4.0, nav)
    assert nav.gone == 1 and link.connection is None and not link.limiter_sees
    link.read(5.0, nav)
    c, _ = s.accept()
    c.send(json.dumps({'at': 1, 'took': True, 'metres': 9.0, 'radians': 0.0, 'sees': []}).encode())
    link.read(6.0, nav)
    assert abs(nav.place.sent - 0.4) < 1e-9, 'a new limiter has its own count'
    c.send(b'{"at": "x"}')
    link.read(7.0, nav)
    assert nav.gone == 2
    for i, bad in enumerate((None, 1, ['1'], [True], [1.0])):
        link.read(8.0, nav)
        c, _ = s.accept()
        c.send(json.dumps({'at': 1, 'took': True, 'metres': 9.0, 'radians': 0.0, 'sees': bad}).encode())
        link.read(9.0, nav)
        assert nav.gone == 3 + i, bad


def test_what_the_limiter_understands(tmp_path):
    """The two programs, not a copy of the format."""
    import limiter
    path = str(tmp_path / 's')
    rules, nav = limiter.Limiter((0.3, 0.0, 0.8), True), Taker()
    core, link = limiter.Core(path, os.getuid(), os.getgid(), rules), nav_core.Link(path, 0.15)
    link.read(0.0, nav)
    core.read(0.0)
    lease = nav_core.Lease(12.345678, True, False, True)
    link.lease(lease, nav)
    core.read(20.0)
    assert rules.lease == lease
    core.write()
    link.read(1.0, nav)
    assert nav.got[-1][2] is True


def test_the_entrance_is_only_heard_from_its_account(tmp_path):
    path = str(tmp_path / 'a')
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    for uid, want in ((os.getuid(), True), (os.getuid() + 1, False)):
        a = nav_core.Alive(path, uid)
        assert a.heard() is False
        s.sendto(b'here', path)
        assert a.heard() is want and a.heard() is False


# ---------------------------------------------------------------- restart from outside


def test_three_restarts_in_ten_minutes():
    done = []
    for t in (0.0, 100.0, 200.0):
        done = restart_navigation.due(done, t)
    assert done == [0.0, 100.0, 200.0] and restart_navigation.due(done, 599.0) is None
    assert restart_navigation.due(done, 600.0) == [100.0, 200.0, 600.0]
    assert restart_navigation.due([1e9], 5.0) == [5.0], 'from before a start of the computer'


# ---------------------------------------------------------------- random


def test_random_requests_go_only_to_places(tmp_path):
    """policy: whatever comes, Nav2 gets a place of the settings, and only one at a time."""
    w = World(tmp_path, lambda c: c.update(budget=[{'window': 60.0, 'distance': 1e6, 'seconds': 1e6, 'actions': 10000}]))
    rnd = random.Random(7)
    value = lambda: rnd.choice(['printer', 'dock', 'lab_door', 'x', '', None, 1, 1e308, True, [1.0, 2.0], {'x': 1}, 'printer ', '0' * 32])
    for i in range(3000):
        m = {'do': rnd.choice(['navigate'] * 6 + ['stop', 'status', 'move', None]), 'id': rnd.choice([f'n{i}', value()]), 'to': value()}
        if rnd.random() < 0.1:
            m[rnd.choice('xyz')] = value()
        w.tick(*[json.dumps(m)] * rnd.choice([0, 1, 2]))
        for k, s in w.goals.items():
            if s == 2 and rnd.random() < 0.05:
                w.goals[k] = rnd.choice([4, 5, 6])
        assert sum(s <= 3 for s in w.goals.values()) <= 1
    assert len(w.sent) > 20 and all(p in PLACES.values() and i.strip('0') and len(i) == 32 for i, p, _ in w.sent)

