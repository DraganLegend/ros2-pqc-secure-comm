"""Do the tests notice when one protection of ../limiter.py is missing? Switches off one at a time; writes no files, needs no ROS."""
import os, pathlib, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
SOURCE = (HERE.parent / 'limiter.py').read_text()
MUTANTS = [  # what is gone, text that occurs exactly once, replacement
    ('starts blocked', 'self.took, self.why = True, \'the limiter', 'self.took, self.why = False, \'the limiter'),
    ('person first', "if alive(self.person):", 'if False:'),
    ('person blocks the AI', "        self.block('a person used the teleop device')\n", ''),
    ('AI speeds after a take-over', 'not self.navigate and not self.took:', 'not self.navigate:'),
    ('AI goal after a take-over', '(self.free if self.lease.clear else not self.took)', '(self.free if self.lease.clear else True)'),
    ('AI speeds in the mode navigate', 'alive(self.agent) and not self.navigate', 'alive(self.agent)'),
    ('own navigation without a core', 'if alive(self.auto) and not self.navigate:', 'if alive(self.auto):'),
    ('input expires', '0 <= now - x.at <= INPUT_S', '0 <= now - x.at'),
    ('only numbers', 'if source is None or not finite(source.speed):', 'if source is None:'),
    ('limit', 'scale = min([1.0, *', 'scale = max([1.0, *'),
    ('unused axes', 'if i in self.limits else 0.0', 'if i in self.limits else source.speed[i]'),
    ('AI is limited', "return 'agent', self.agent, True", "return 'agent', self.agent, False"),
    ('goal of the AI is limited', "return 'navigation', self.auto, not self.lease.clear", "return 'navigation', self.auto, False"),
    ('person is not limited', "return 'teleop', self.person, False", "return 'teleop', self.person, True"),
    ('navigation is not limited', "return 'navigation', self.auto, False", "return 'navigation', self.auto, True"),
    ('pause: forget', '            if now - self.cycle > GAP_S + 1e-9:\n', '            if False:\n'),
    ('pause: inputs', '                self.person = self.auto = self.agent = self.way = None\n', ''),
    ('pause: core', '                self.on_core_gone()\n                self.person', '                self.person'),
    ('pause: messages that waited', 'return self.cycle is not None and now - self.cycle > GAP_S + 1e-9 or', 'return'),
    ('pause: messages that come late', 'or self.settled is not None and now < self.settled', ''),
    ('hand-back while the person drives', 'if self.person and now - self.person.at <= INPUT_S:', 'if False:'),
    ('hand-back after a later block', 'if blocks not in (None, self.blocks):', 'if False:'),
    ('hand-back needs the core', 'if self.navigate and not (self.fresh(now) and self.lease.clear):', 'if False:'),
    ('hand-back needs the end of the goal', 'not (self.fresh(now) and self.lease.clear):', 'not self.fresh(now):'),
    ('hand-back forgets speeds', "False, '', None, None", "False, '', self.auto, self.agent"),
    ('device that always sends', 'if self.idle_zeros and not any(speed):', 'if False:'),
    ('enabling switch without a speed', 'if self.idle_zeros and not any(speed):', 'if not any(speed):'),
    ('letting go stops at once', '            self.person = None\n            return False', '            return False'),
    ('lease expires', 'now - self.lease.made <= LEASE_S', 'True'),
    ('lease says stop', 'self.lease.valid and now', 'now'),
    ('lease only from the core', 'if from_core and lease', 'if lease'),
    ('lease from the future', 'lease.made <= now and (', '('),
    ('older lease', 'lease.made >= self.lease.made', 'True'),
    ('left over: new goal', 'self.free, self.ended, self.moved = False, False, now', 'pass'),
    ('left over: ended', 'self.free, self.ended, self.moved = False, False, now', 'self.free, self.ended, self.moved = False, True, now'),
    ('left over: still moving', '        if not self.free and any(speed):\n', '        if False:\n'),
    ('left over: zeros', 'if not self.free and any(speed):', 'if not self.free:'),
    ('left over: pause', 'now - self.moved > INPUT_S or', 'now - self.moved > 0.0 or'),
    ('left over: replaced', 'now - self.other > SWITCH_S', 'False'),
    ('left over: replaced at once', 'now - self.other > SWITCH_S', 'True'),
    ('left over: replaced counts from the first', '(now if self.other is None else self.other) if lease.other', 'now if lease.other'),
    ('left over: without a take-over', '(self.free if self.lease.clear else not self.took)', '(self.free or not self.took if self.lease.clear else not self.took)'),
    ('nobody\'s speeds: this late', 'theirs = self.theirs is not None and now - self.theirs <= AFTER_S', 'theirs = True'),
    ('nobody\'s speeds: end of a person\'s goal', 'now - self.theirs <= AFTER_S', 'now - self.theirs <= 0.0'),
    ('nobody\'s speeds: for a while', 'if now - self.stray > INPUT_S:', 'if False:'),
    ('nobody\'s speeds: not the first ones', 'if now - self.stray > INPUT_S:', 'if True:'),
    ('nobody\'s speeds: counted from the last silence', 'if not any(speed) or not (self.auto and now - self.auto.at <= INPUT_S):', 'if not any(speed):'),
    ('nobody\'s speeds: counted from the last zero', 'if not any(speed) or not (self.auto and now - self.auto.at <= INPUT_S):', 'if not (self.auto and now - self.auto.at <= INPUT_S):'),
    ('way that was let through: metres', 'self.metres += math.hypot(*self.speed[:2]) * since', 'pass'),
    ('way that was let through: turns', 'self.radians += abs(self.speed[TURN]) * since', 'pass'),
    ('way that was let through: pause', 'min(now - self.cycle, 2 * GAP_S) if', 'now - self.cycle if'),
    ('core gone', 'self.lease, self.other, self.theirs, self.free, self.ended, self.moved = None, None, None, False, False, None', 'pass'),
    ('core gone: whose speeds', 'self.lease, self.other, self.theirs, self.free, self.ended, self.moved = None, None, None, False, False, None', 'self.lease = None'),
    ('way: used', 'if self.veto and not', 'if False and not'),
    ('way: off', 'if self.veto and not', 'if not'),
    ('way: blocked', 'self.way[1] is True and 0', '0'),
    ('way: too old', 'self.way[1] is True and 0 <= now - self.way[0] <= INPUT_S', 'self.way[1] is True'),
    ('late resume', "if type(request) is dict and (waiting or request.get('do') == 'block'):", 'if type(request) is dict:'),
    ('silent command connection', "len(line) < 1000 and now < end:", 'len(line) < 1000:'),
    ('silent command connection, nothing sent', 'except BlockingIOError:\n                if now < end:\n', 'except BlockingIOError:\n                if True:\n'),
    ('many command connections', 'while len(self.open) < 4 and', 'while'),
    ('other account', 'if self.connection or peer_uid(new) != self.uid:', 'if self.connection:'),
    ('second connection', 'if self.connection or peer_uid(new) != self.uid:', 'if peer_uid(new) != self.uid:'),
    ('core: length', 'json.loads(data) if len(data) <= 256 else None', 'json.loads(data)'),
    ('core: fields', "set(m) == {'made', 'valid', 'clear', 'other', 'sees'} and", ''),
    ('core: time', "and type(m['made']) is int", ''),
    ('core: types', "and all(type(m[k]) is bool for k in ('valid', 'clear', 'other'))", ''),
    ('core: range', 'and 0 <= m[\'made\'] < 2 ** 63', ''),
    ('core: bad text ends the connection', '            else:\n                self.drop()\n', ''),
    ('core: gone', '        self.connection = None\n        self.rules.on_core_gone()\n', '        self.connection = None\n'),
    ('core: floods', 'for _ in range(20):', 'while True:'),
    ('core: does not read', '            except BlockingIOError:\n                pass  # it', '            except ZeroDivisionError:\n                pass  # it'),
    ('core socket: rights', 'os.chmod(path, 0o660)', 'pass'),
    ('deaf: never', 'if now - self.since[name][0] > limit:', 'if False:'),
    ('deaf: thread that works', 'if name in old and old[name][1] == done else', 'if name in old else'),
    ('deaf: read in between', 'old, self.since = self.since, {}\n', 'old = self.since\n'),
    ('deaf: after a pause', ' or now - self.asked > 2:', ':'),
    ('deaf: takes the message', 'socket.MSG_PEEK | socket.MSG_DONTWAIT', 'socket.MSG_DONTWAIT'),
    ('deaf: nothing arrives', "and int(port) in ports", ''),
    ('deaf: thread with the clock', "name == 'dds.ev' or", ''),
    ('deaf: progress', '(switches, *times)', '()'),
    ('core: what it sees', "and type(m['sees']) is list and all(type(n) is int for n in m['sees'])", ''),
    ('apart: never', 'return now - self.since > APART_S and', 'return False and'),
    ('apart: at once', 'now - self.since > APART_S and ', ''),
    ('apart: new process', 'now - self.started > NEW_S and ', ''),
    ('apart: the robot drives', ' and now - self.moved > still', ''),
    ('apart: it has driven meanwhile', 'still = WORKS_S if self.moved > self.since else STILL_S', 'still = STILL_S'),
    ('apart: it drove before', 'still = WORKS_S if self.moved > self.since else STILL_S', 'still = WORKS_S'),
    ('apart: one is enough', 'all(m >= o for m, o in zip(mine, other))', 'any(m >= o for m, o in zip(mine, other))'),
    ('apart: the other one sees fewer', 'all(m >= o for', 'all(m == o for'),
    ('apart: other settings', 'len(other) != len(mine) or', ''),
    ('apart: found each other in between', '            self.since = None\n            return False', '            return False'),
    ('service manager hears nothing', "def still_here(text=b'WATCHDOG=1'):", "def still_here(text=b''):"),
    ('journal is stuck', 'except OSError:\n        pass\n\n\ndef main', 'except ZeroDivisionError:\n        pass\n\n\ndef main'),
]
RUN = '''import runpy, sys, types
source, sys.path[:0] = sys.stdin.read(), [{0!r}, {0!r} + '/motion']
limiter = sys.modules['limiter'] = types.ModuleType('limiter')
exec(compile(source, 'limiter.py', 'exec'), limiter.__dict__)
import on_product, pytest
sys.exit(pytest.main(['-x', '-q', '--tb=line', '-p', 'no:cacheprovider', {0!r} + '/test_limiter.py', {0!r} + '/motion/test_spec.py']))'''.format(str(HERE))


def tests(source):
    r = subprocess.run([sys.executable, '-B', '-c', RUN], input=source, capture_output=True, text=True, timeout=100, env={**os.environ, 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'})
    return r.returncode, next((x for x in r.stdout.splitlines() if x.startswith('FAILED')), (r.stdout + r.stderr)[-200:])


def one(mutant):
    name, old, new = mutant
    if SOURCE.count(old) != 1:
        return name, 'BROKEN', f'the text occurs {SOURCE.count(old)} times'
    try:
        compile(SOURCE.replace(old, new), name, 'exec')
        code, said = tests(SOURCE.replace(old, new))
    except SyntaxError as e:
        return name, 'BROKEN', str(e)
    except subprocess.TimeoutExpired:
        return name, 'noticed', 'does not end'
    return name, {0: 'SURVIVED', 1: 'noticed'}.get(code, 'BROKEN'), said


if __name__ == '__main__':
    code, said = tests(SOURCE)
    if code:
        sys.exit(f'the unchanged limiter.py fails: {said}')
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        results = list(pool.map(one, MUTANTS))
    for name, state, said in results:
        print(f'{state:9} {name:42} {said[:110]}')
    noticed = sum(state == 'noticed' for _, state, _ in results)
    print(f'{noticed} of {len(results)} noticed')
    sys.exit(noticed != len(results))
