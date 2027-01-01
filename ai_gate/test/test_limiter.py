"""Rules of ../limiter.py that the tests of the design (motion/) do not have: six axes, what waits during a pause, the two sockets."""
import json, math, os, pathlib, socket, sys, threading, time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import limiter  # noqa: E402
from limiter import APART_S, CLOCK_S, DEAF_S, NEW_S, WORKS_S, Apart, Ears, GAP_S, at_work, INPUT_S, PERIOD, ZERO, Control, Core, Lease, Limiter  # noqa: E402

SLOW, FAST = (0.2, 0.0, 0.0, 0.0, 0.0, 0.1), (2.0, 0.5, 0.4, 0.3, 0.2, 5.0)


def velocity(now=0.0, **kw):
    lim = Limiter((0.3, 0.0, 0.8), **kw)
    assert lim.hand_back(now) is None
    lim.output(now)
    return lim


@pytest.mark.parametrize('speed,want', [
    (SLOW, SLOW),
    ((0.6, 0.0, 0.0, 0.0, 0.0, 0.8), (0.3, 0.0, 0.0, 0.0, 0.0, 0.4)),
    ((0.2, 0.0, 9.0, 9.0, 9.0, 0.1), SLOW),        # the three axes that a base on the ground does not have
    ((0.2, 0.01, 0.0, 0.0, 0.0, 0.1), ZERO),       # an axis with the limit 0
    ((0.2, 0.0, math.nan, 0.0, 0.0, 0.1), ZERO),   # not a number, also where it would not be used
    ((0.2, 0.0, 0.0, math.inf, 0.0, 0.1), ZERO),
])
def test_six_axes_of_the_ai(speed, want):
    lim = velocity()
    lim.on_agent(0.05, speed)
    assert lim.output(0.05)[0] == pytest.approx(want)


def test_sideways_with_a_limit():
    lim = Limiter((0.3, 0.1, 0.8))
    lim.hand_back(0.0)
    lim.on_agent(0.0, (0.3, 0.2, 0.0, 0.0, 0.0, 0.0))
    assert lim.output(0.0)[0] == pytest.approx((0.15, 0.1, 0.0, 0.0, 0.0, 0.0))


@pytest.mark.parametrize('say', ['on_teleop', 'on_autonomy'])
def test_people_are_not_limited_on_any_axis(say):
    lim = velocity()
    getattr(lim, say)(0.05, FAST, 'some_frame')
    assert lim.output(0.05) == (FAST, 'some_frame')


@pytest.mark.parametrize('axis', range(6))
def test_every_axis_counts_as_a_person(axis):
    speed = tuple(0.1 * (i == axis) for i in range(6))
    lim = velocity(idle_zeros=True)
    lim.on_teleop(0.05, ZERO)
    assert not lim.took
    lim.on_teleop(0.05, speed)
    assert lim.took and lim.output(0.05)[0] == speed


@pytest.mark.parametrize('axis', range(6))
def test_every_axis_counts_as_motion_that_is_left_over(axis):
    speed = tuple(0.1 * (i == axis) for i in range(6))
    lim = Limiter((0.3, 0.0, 0.8), navigate=True)
    for i in range(1, 40):
        t = i * PERIOD
        lim.on_lease(t, Lease(t, True, True), True)
        lim.on_autonomy(t, speed)
        assert lim.output(t)[0] == ZERO


def test_every_message_after_a_pause_is_old_for_a_while():
    lim = velocity()
    assert not lim.stale(0.05) and not lim.stale(GAP_S)
    assert lim.stale(5.0)                       # before anything is used
    lim.output(5.0)
    assert lim.gaps == 1 and lim.longest == 5.0
    assert lim.stale(5.0 + PERIOD) and not lim.stale(5.0 + GAP_S)
    lim.output(5.05), lim.output(5.1), lim.output(5.15)
    assert lim.gaps == 1


def test_a_pause_does_not_change_who_has_control():
    for took in (False, True):
        lim = velocity()
        lim.took = took
        lim.output(5.0)
        assert lim.took is took


def test_after_a_pause_nobody_knows_whose_goal_it_is():
    lim = Limiter((0.3, 0.0, 0.8), navigate=True)
    for i in range(1, 20):
        lim.on_lease(i * PERIOD, Lease(i * PERIOD, True, True, True), True)
        lim.output(i * PERIOD)
    assert lim.free
    lim.output(5.0)  # it may have missed a goal of the AI
    lim.on_lease(5.05, Lease(5.05, True, True, True), True)
    lim.on_autonomy(5.05, FAST)
    assert lim.output(5.05)[0] == ZERO


def test_way_that_was_let_through():
    """The core compares it with what the wheels report."""
    lim = Limiter((0.3, 0.4, 0.8))
    lim.hand_back(0.0)
    for i in range(41):  # 1 s of the AI, over its limits, then zeros
        if i < 20:
            lim.on_agent(i * PERIOD, (-0.6, 0.8, 0.0, 0.0, 0.0, 0.8))
        elif i == 20:
            lim.on_agent(i * PERIOD, ZERO)
        lim.output(i * PERIOD)
    assert lim.metres == pytest.approx(0.5) and lim.radians == pytest.approx(0.4)
    lim.on_teleop(41 * PERIOD, (0.0, 0.0, 0.0, 0.0, 0.0, -1.0))
    lim.output(41 * PERIOD)
    lim.output(99.0)  # this process was stopped: the base has not gone on for all that time
    assert lim.metres == pytest.approx(0.5) and lim.radians == pytest.approx(0.4 + 2 * GAP_S)


def test_no_hand_back_while_the_device_sends():
    lim = velocity()
    lim.on_teleop(1.0, ZERO)
    assert 'teleop' in lim.hand_back(0.99 + INPUT_S) and lim.took
    assert lim.hand_back(1.01 + INPUT_S) is None and not lim.took


def test_start_does_not_undo_what_a_person_did_during_the_checks():
    lim = Limiter((0.3, 0.0, 0.8))
    before = lim.blocks
    lim.block('test')
    assert lim.hand_back(9.0, before) and lim.took
    assert lim.hand_back(9.0, lim.blocks) is None and not lim.took


def test_block():
    lim = velocity()
    lim.block('test')
    lim.on_agent(0.05, SLOW)
    assert lim.output(0.05)[0] == ZERO
    lim.on_autonomy(0.1, FAST)
    assert lim.output(0.1)[0] == FAST


# ---- commands of root

@pytest.fixture
def control(tmp_path):
    path, asked = str(tmp_path / 's'), []
    server = socket.socket(socket.AF_UNIX)
    server.bind(path)
    server.listen()

    def answer(request):
        asked.append(request)
        return {'ok': True}
    c = Control(server, answer)

    def connect():
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(1)
        s.connect(path)
        return s
    return c, connect, asked


def test_command(control):
    c, connect, asked = control
    s = connect()
    c.serve(0.0)
    s.sendall(b'{"do": "sta')
    c.serve(0.1)
    s.sendall(b'tus"}\n')
    c.serve(0.2)
    assert json.loads(s.recv(1000)) == {'ok': True} and s.recv(1) == b'' and asked == [{'do': 'status'}] and not c.open


@pytest.mark.parametrize('do,used', [('resume', False), ('block', True)])
def test_command_of_somebody_who_has_given_up(control, do, used):
    c, connect, asked = control
    s = connect()
    s.sendall(json.dumps({'do': do}).encode() + b'\n')
    s.close()
    c.serve(0.0)
    assert bool(asked) is used and not c.open


@pytest.mark.parametrize('text', [b'nonsense\n', b'[]\n', b'x' * 5000, b'\xff\n'], ids=['text', 'list', 'long', 'bytes'])
def test_command_that_is_none(control, text):
    c, connect, asked = control
    s = connect()
    s.sendall(text)
    for t in range(3):
        c.serve(float(t))
    try:
        assert s.recv(10) == b''
    except ConnectionResetError:  # closed before all of it was read
        pass
    assert not asked and not c.open


def test_silent_and_too_many_connections_do_not_hold_up_anything(control):
    c, connect, asked = control
    held = [connect() for _ in range(6)]
    c.serve(0.0)
    assert len(c.open) == 4
    c.serve(1.1)
    c.serve(1.1)
    held[5].sendall(b'{"do": "block"}\n')
    c.serve(1.15)
    assert asked == [{'do': 'block'}]


def test_command_that_never_ends(control):
    c, connect, asked = control
    s = connect()
    for t in (0.0, 0.5, 1.1):
        s.sendall(b' ')
        c.serve(t)
    assert not c.open


# ---- the navigation core (the rest is in limiter_checks.py core, with real processes and accounts)

@pytest.fixture
def core(tmp_path):
    lim = Limiter((0.3, 0.0, 0.8), navigate=True)
    path = str(tmp_path / 'c')
    c = Core(path, os.getuid(), os.getgid(), lim)

    def connect():
        s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        s.settimeout(1)
        s.connect(path)
        c.read(time.monotonic())
        return s
    return c, connect, lim


GOOD = {'made': 5_000_000_000, 'valid': True, 'clear': False, 'other': True, 'sees': [1, 0]}


def test_word_of_the_core():
    assert Core.parse(json.dumps(GOOD).encode()) == Lease(5.0, True, False, True, (1, 0))


@pytest.mark.parametrize('bad', [
    b'', b'x', b'[]', b'null', b'5', b'\xff\xfe', json.dumps(GOOD).encode() + b' ' * 200, json.dumps({**GOOD, 'x': 1}).encode(),
    *(json.dumps({k: v for k, v in GOOD.items() if k != gone}).encode() for gone in GOOD),
    *(json.dumps({**GOOD, k: v}).encode() for k in GOOD for v in (None, 1.5, '1', [], -1) if (k, v) != ('sees', [])),
    *(json.dumps({**GOOD, 'sees': v}).encode() for v in ({}, [1.0], [True], ['1'], [None], [[]])),
    *(json.dumps({**GOOD, k: 1}).encode() for k in ('valid', 'clear', 'other')),
    json.dumps({**GOOD, 'made': True}).encode(), json.dumps({**GOOD, 'made': 2 ** 70}).encode(), b'[' * 256,
], ids=lambda b: str(b[:60]))
def test_anything_else(bad):
    assert Core.parse(bad) is None


def test_length_limit_is_exact():
    text = json.dumps(GOOD).encode()
    assert Core.parse(text + b' ' * (256 - len(text))) and not Core.parse(text + b' ' * (257 - len(text)))


def test_core_talks_and_leaves(core):
    c, connect, lim = core
    s = connect()
    s.send(json.dumps(GOOD).encode())
    c.read(6.0)
    assert lim.lease == Lease(5.0, True, False, True, (1, 0))
    c.write()
    lim.metres, lim.radians = 1.23456, 1e6
    s.recv(300)
    c.write([2, 1])
    said = json.loads(s.recv(300))
    assert said.pop('at') <= time.monotonic_ns() and said == {'took': True, 'metres': 1.2346, 'radians': 1e6, 'sees': [2, 1]}
    s.close()
    c.read(6.1)
    assert lim.lease is None and c.connection is None


def test_core_that_does_not_read_does_not_hold_up_anything(core):
    c, connect, lim = core
    s = connect()
    t0 = time.monotonic()
    for _ in range(2000):
        c.write()
    assert time.monotonic() - t0 < 1 and c.connection and s


def test_core_that_sends_too_much_is_read_in_parts(core):
    c, connect, lim = core
    s = connect()
    s.setblocking(False)
    sent = 0
    for t in range(3):
        try:
            while True:
                s.send(json.dumps({**GOOD, 'made': sent}).encode())
                sent += 1
        except BlockingIOError:
            pass
        c.read(6.0)
        assert lim.lease.made == pytest.approx(min(sent, 20 * (t + 1)) / 1e9 - 1e-9)


def test_another_account_is_not_the_core(core):
    c, connect, lim = core
    c.uid += 1
    s = connect()
    assert s.recv(10) == b'' and c.connection is None


def test_second_connection(core):
    c, connect, lim = core
    first, second = connect(), connect()
    assert second.recv(10) == b''
    first.send(json.dumps(GOOD).encode())
    c.read(6.0)
    assert lim.lease


def test_socket_of_a_process_that_was_killed_is_replaced(core, tmp_path):
    Core(str(tmp_path / 'c'), os.getuid(), os.getgid(), Limiter((0.3, 0.0, 0.8)))
    assert (tmp_path / 'c').stat().st_mode & 0o777 == 0o660


def test_text_for_the_journal_never_blocks():
    r, w = os.pipe()
    os.set_blocking(w, False)
    old = os.dup(1)
    try:
        os.dup2(w, 1)
        for _ in range(2000):
            limiter.say('x' * 100)
    finally:
        os.dup2(old, 1)
    os.close(r)


# ---- programs that never hear each other


def apart(mine, other, seconds=100, way=lambda t: 0.0, started=-100.0):
    """Asked once a second from the time 0: when it says for the first time that this process misses somebody. mine, other: counts, or a function of the time."""
    a = Apart(started)
    for t in range(seconds):
        if a.missing(float(t), *(x(t) if callable(x) else x for x in (mine, other)), way(t)):
            return t


def test_who_sees_fewer_for_long_ends_itself():
    assert apart([1, 1], [2, 1]) == apart([2, 0], [1, 1]) == APART_S + 1


def test_only_who_sees_fewer():
    assert apart([2, 1], [1, 1]) is apart([2, 1], [2, 1]) is apart([0, 0], [0, 0]) is None


def test_nobody_to_compare_with():
    """No connection, or settings that do not fit."""
    assert apart([0, 0], []) is apart([0, 0], [1]) is apart([0], [1, 1]) is None


def test_finding_each_other_takes_a_while():
    assert apart([1, 1], lambda t: [2, 1] if t % 10 else [1, 1]) is None
    assert apart(lambda t: [int(t > APART_S - 1), 1], [1, 1]) is None


def test_not_in_a_new_process():
    assert apart([0], [1], started=0.0) == NEW_S + 1


def test_not_while_the_robot_drives():
    assert apart([1], [2], way=lambda t: 0.1 * t) is None
    assert apart([1], [2], way=lambda t: 0.1 * min(t, 40)) == 40 + WORKS_S + 1


def test_soon_if_the_robot_has_not_moved_since():
    """It drove until Nav2 was started again (at 20), and stands since then."""
    assert apart([1], lambda t: [1 + (t >= 20)], way=lambda t: 0.1 * min(t, 20)) == 20 + APART_S + 1


def test_the_last_way_was_just_now():
    a = Apart(-100.0)
    assert not a.missing(0.0, [1], [1], 0.0) and not a.missing(1.0, [1], [2], 0.0)
    assert not a.missing(11.5, [1], [2], 0.1) and a.missing(1.0 + WORKS_S + 12, [1], [2], 0.1)


# ---- a library that hangs


def listen_for(ears, seconds, start=0.0):
    """Asked in every period, like in the program: the time of the first "deaf", or None."""
    for i in range(round(seconds / PERIOD)):
        if ears.deaf(start + i * PERIOD):
            return start + i * PERIOD


def test_thread_that_hangs():
    ears = Ears(lambda: {'dds.udp.7410': (DEAF_S, 5)})
    assert DEAF_S < listen_for(ears, 60) <= DEAF_S + 1.1
    assert listen_for(Ears(lambda: {'dds.ev.0': (CLOCK_S, 5)}), 60) > CLOCK_S
    assert Ears(lambda: {}).deaf(0.0) is None


def test_threads_that_work():
    now = [0]

    def busy():
        now[0] += 1
        return {'a': (DEAF_S, now[0]), **({'b': (DEAF_S, 7)} if now[0] % 3 else {}), 'c': (CLOCK_S, now[0] // 5)}  # b: nothing to do in between
    assert listen_for(Ears(busy), 60) is None


def test_what_waited_while_this_process_was_stopped_does_not_count():
    ears = Ears(lambda: {'a': (DEAF_S, 5)})
    assert listen_for(ears, 2) is None
    assert not ears.deaf(10.0)
    assert listen_for(ears, DEAF_S, 10.0) is None


def test_real_threads():
    """Always the same bytes: what waits in the socket looks the same, whether the thread reads or hangs."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as a, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as b:
        a.bind(('127.0.0.1', 0))
        port, turn, answer, end = a.getsockname()[1], threading.Event(), threading.Event(), []

        def read(name):
            pathlib.Path(f'/proc/self/task/{threading.get_native_id()}/comm').write_text(name)
            answer.set()
            while not end:
                turn.wait()
                turn.clear()
                if not end:
                    a.recv(9)
                answer.set()

        def step():
            answer.clear()
            turn.set()
            assert answer.wait(5)
            time.sleep(0.05)  # until it sleeps again
        udp, clock = f'dds.udp.{port}', 'dds.ev.7'
        thread = threading.Thread(target=read, args=(udp,), daemon=True)
        thread.start()
        assert answer.wait(5)
        assert udp not in at_work()  # nothing arrives, so it may sleep
        for _ in range(3):
            b.sendto(b'same', a.getsockname())
        time.sleep(0.05)
        limit, first = at_work()[udp]
        assert limit == DEAF_S and at_work()[udp][1] == first and limiter.unread() == {port}  # it hangs; and this only looks
        step()
        assert at_work()[udp][1] != first  # it reads
        pathlib.Path(f'/proc/self/task/{thread.native_id}/comm').write_text(clock)
        step()
        step()
        assert limiter.unread() == set() and udp not in at_work()
        limit, first = at_work()[clock]
        assert limit == CLOCK_S and at_work()[clock][1] == first
        end.append(True)
        turn.set()
        thread.join()
        assert clock not in at_work()


def test_word_to_the_service_manager(tmp_path, monkeypatch):
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.bind(str(tmp_path / 'notify'))
        s.settimeout(1)
        monkeypatch.setenv('NOTIFY_SOCKET', str(tmp_path / 'notify'))
        limiter.still_here()
        assert s.recv(99) == b'WATCHDOG=1'
    limiter.still_here()  # nobody there
    monkeypatch.delenv('NOTIFY_SOCKET')
    limiter.still_here()
