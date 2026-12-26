"""Switch off one protection of spec.py at a time and check that a test notices. Writes no files."""
import os, pathlib, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).parent
SOURCE = (HERE / "spec.py").read_text(encoding="utf-8")
MUTANTS = [  # protection, text that occurs exactly once in spec.py, replacement
    ("lease expires", 'now - self.lease.made <= LEASE_S', 'True'),
    ("lease says stop", 'self.lease.valid and now', 'now'),
    ("lease only from the core", 'if from_core and lease', 'if lease'),
    ("lease from the future", 'lease.made <= now and (', '('),
    ("older lease", 'lease.made >= self.lease.made', 'True'),
    ("last speed of the agent's goal", 'if lease.clear and not (self.lease and self.lease.clear):', 'if False:'),
    ("autonomy after a take-over", '(self.lease.clear or not self.took)', 'True'),
    ("agent after a take-over", 'and not self.navigate and not self.took', 'and not self.navigate'),
    ("agent speeds in navigate mode", 'alive(self.agent) and not self.navigate', 'alive(self.agent)'),
    ("person first", 'if alive(self.person):', 'if False:'),
    ("person latches", 'self.took, self.person = True, (now, v, w)', 'self.person = (now, v, w)'),
    ("starts blocked", 'self.took, self.lease, self.auto, self.agent, self.person, self.cycle = True', 'self.took, self.lease, self.auto, self.agent, self.person, self.cycle = False'),
    ("hand-back needs the core", 'ready = not self.navigate or self.fresh(now) and self.lease.clear', 'ready = True'),
    ("hand-back needs a clear lease", 'self.fresh(now) and self.lease.clear\n        if', 'self.fresh(now)\n        if'),
    ("hand-back while the person drives", 'if ready and not (self.person and now - self.person[0] <= INPUT_S):', 'if ready:'),
    ("hand-back forgets speeds", 'self.took, self.auto, self.agent = False, None, None', 'self.took = False'),
    ("input expires", '0 <= now - x[0] <= INPUT_S', '0 <= now - x[0]'),
    ("stopped limiter", 'if self.cycle is not None and now - self.cycle > 2 * LIMITER_S:', 'if False:'),
    ("bad numbers", 'if source is None or not finite(*source[1:]):', 'if source is None:'),
    ("speed limit v", 'min(1.0, self.v / abs(v) if v else 1.0, ', 'min(1.0, '),
    ("speed limit w", ', self.w / abs(w) if w else 1.0)', ')'),
    ("agent's goal is limited", 'self.auto, self.navigate and not self.lease.clear', 'self.auto, False'),
    ("person's goal is not limited", 'self.auto, self.navigate and not self.lease.clear', 'self.auto, True'),
    ("agent's speed is limited", 'return self.agent, True', 'return self.agent, False'),
    ("driver timeout in the distance", '+ LIMITER_S + limits.driver', '+ LIMITER_S'),
    ("braking distance", ' + limits.v ** 2 / (2 * limits.brake)', ''),
    ("one goal at a time", "'busy' if self.goal or seen['active'] or", "'busy' if"),
    ("unanswered goal: start", "seen['active'] or not self.settled(now, seen)", "seen['active']"),
    ("unanswered goal: lease", 'not ours and self.settled(now, seen)', 'not ours'),
    ("unanswered goal: time", 'self.first) > SETTLE_S', 'self.first) > 0.0'),
    ("goals from before a restart", 'self.sent.get(i, self.first)', 'self.sent.get(i, -99.0)'),
    ("checks at the start", 'else self.wrong(now, seen, goal)', 'else None'),
    ("id on disk", 'self.disk.append(goal_id)', 'pass'),
    ("E-stop", "if seen['estop'] is not False:", "if seen['estop']:"),
    ("active goals unknown", "if seen['active'] is None:", "if False:"),
    ("goal that nobody stands behind", 'if ours - ({goal.id} if goal else set()):', 'if False:'),
    ("person has control", "if seen['took'] is not False:", "if False:"),
    ("person unknown", "if seen['took'] is not False:", "if seen['took']:"),
    ("entrance gone", "if not (finite(seen['link']) and now - seen['link'] <= LINK_S):", "if False:"),
    ("pose age", "0 <= now - seen['pose_at'] <= self.limits.pose_age", "True"),
    ("pose from the future", "0 <= now - seen['pose_at'] <=", "now - seen['pose_at'] <="),
    ("pose NaN", "finite(seen['pose_at'], *seen['pose'])", "finite(seen['pose_at'])"),
    ("area", "if not self.inside(*seen['pose'], reaction(self.limits)):", "if False:"),
    ("reaction distance", "seen['pose'], reaction(self.limits))", "seen['pose'], 0.0)"),
    ("measured speed", "if not (finite(seen['speed']) and abs(seen['speed']) <= self.limits.v * 1.1):", "if False:"),
    ("backwards", "abs(seen['speed'])", "seen['speed']"),
    ("time", 'if not now - goal.started <= self.limits.seconds:', 'if False:'),
    ("distance", "if not seen['travelled'] - goal.travelled <= self.limits.distance:", 'if False:'),
    ("end of the goal", "if self.goal and self.goal.id in seen['ended']:", 'if False:'),
    ("cancel", 'return Lease(now, clear or bool(self.goal) and not stray, clear), stray, why', 'return Lease(now, clear or bool(self.goal) and not stray, clear), set(), why'),
]


RUN = """import sys, types
sys.path.insert(0, '.')
spec = sys.modules['spec'] = types.ModuleType('spec')
exec(compile(sys.stdin.buffer.read().decode(), 'spec.py', 'exec'), spec.__dict__)
import pytest
sys.exit(pytest.main(['-x', '-q', '--tb=line', '-p', 'no:cacheprovider', 'test_spec.py']))"""


def pytest_in(source):
    """The changed text goes to the test process through a pipe. Nothing is written, so nothing has to be deleted."""
    r = subprocess.run([sys.executable, "-B", "-c", RUN], input=source, cwd=HERE, capture_output=True, text=True, timeout=50,
                       encoding="utf-8", env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
    failed = re.search(r"^(?:FAILED|ERROR) \S*?::(.*)$", r.stdout, re.M)
    return r.returncode, failed[1][:90] if failed else (r.stdout + r.stderr)[-200:]


def one(m):
    name, old, new = m
    if SOURCE.count(old) != 1:
        return name, "BROKEN", f"text occurs {SOURCE.count(old)} times"
    code, info = pytest_in(SOURCE.replace(old, new))
    return name, {0: "SURVIVED", 1: "killed"}.get(code, "BROKEN"), info  # 1 = a test failed; others = pytest did not run


if __name__ == "__main__":
    start = time.monotonic()
    code, info = pytest_in(SOURCE)
    if code:
        sys.exit(f"the unchanged spec.py already fails: {info}")
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        results = list(pool.map(one, MUTANTS))
    for name, state, info in results:
        print(f"{state:9} {name:34} {info}")
    killed = sum(s == "killed" for _, s, _ in results)
    print(f"{killed} of {len(results)} mutants killed, {time.monotonic() - start:.1f} s")
    sys.exit(killed != len(results))
