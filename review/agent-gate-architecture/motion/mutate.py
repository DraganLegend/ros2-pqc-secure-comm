"""Switch off one protection of spec.py at a time and check that a test notices. Writes no files."""
import os, pathlib, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).parent
SOURCE = (HERE / "spec.py").read_text(encoding="utf-8")
MUTANTS = [  # protection, text that occurs exactly once in spec.py, replacement
    ("lease expires", "now - self.lease.made <= LEASE_S", "True"),
    ("lease says stop", "self.lease.valid and now", "now"),
    ("lease only from the core", "if from_core and lease", "if lease"),
    ("lease from the future", "lease.made <= now and (", "("),
    ("older lease", "lease.made >= self.lease.made", "True"),
    ("autonomy after a take-over", "(self.free if self.lease.clear else not self.took)", "(self.free if self.lease.clear else True)"),
    ("agent after a take-over", "and not self.navigate and not self.took", "and not self.navigate"),
    ("agent speeds in navigate mode", "alive(self.agent) and not self.navigate", "alive(self.agent)"),
    ("person first", "if alive(self.person):", "if False:"),
    ("starts blocked", "self.took, self.lease, self.auto, self.agent, self.person, self.cycle = True", "self.took, self.lease, self.auto, self.agent, self.person, self.cycle = False"),
    ("hand-back needs the core", "ready = not self.navigate or self.fresh(now) and self.lease.clear", "ready = True"),
    ("hand-back needs a clear lease", "self.fresh(now) and self.lease.clear\n        if", "self.fresh(now)\n        if"),
    ("hand-back while the person drives", "if ready and not (self.person and now - self.person[0] <= INPUT_S):", "if ready:"),
    ("hand-back forgets speeds", "self.took, self.auto, self.agent = False, None, None", "self.took = False"),
    ("input expires", "0 <= now - x[0] <= INPUT_S", "0 <= now - x[0]"),
    ("stopped limiter", "if self.cycle is not None and now - self.cycle > GAP_S + 1e-9:", "if False:"),
    ("bad numbers", "if source is None or not finite(*source[1:]):", "if source is None:"),
    ("speed limit v", "min(1.0, self.v / abs(v) if v else 1.0, ", "min(1.0, "),
    ("speed limit w", ", self.w / abs(w) if w else 1.0)", ")"),
    ("agent's goal is limited", "return self.auto, not self.lease.clear", "return self.auto, False"),
    ("person's goal is not limited", "return self.auto, not self.lease.clear", "return self.auto, True"),
    ("agent's speed is limited", "return self.agent, True", "return self.agent, False"),
    ("driver timeout in the distance", "+ GAP_S + limits.driver", "+ GAP_S"),
    ("braking distance", " + limits.v ** 2 / (2 * limits.brake)", ""),
    ("checks at the start", "else self.wrong(now, seen, goal)  #", "else None  #"),
    ("id on disk", "self.disk.append(goal_id)", "pass"),
    ("E-stop", "if seen['estop'] is not False:", "if seen['estop']:"),
    ("active goals unknown", "        if active is None:\n            return 'the nav", "        if False:\n            return 'the nav"),
    ("goal that nobody stands behind", "if active & set(self.disk) - ({goal.id} if goal else set()):", "if False:"),
    ("person has control", "if seen['took'] is not False:", "if False:"),
    ("person unknown", "if seen['took'] is not False:", "if seen['took']:"),
    ("entrance gone", "if not (finite(seen['link']) and now - seen['link'] <= LINK_S):", "if False:"),
    ("pose age", "0 <= now - seen['pose_at'] <= self.limits.pose_age", "True"),
    ("pose from the future", "0 <= now - seen['pose_at'] <=", "now - seen['pose_at'] <="),
    ("pose NaN", "finite(seen['pose_at'], *seen['pose'])", "finite(seen['pose_at'])"),
    ("area", "if not self.inside(*seen['pose'], reaction(self.limits) + self.limits.error):", "if False:"),
    ("reaction distance", "reaction(self.limits) + self.limits.error)", "self.limits.error)"),
    ("measured speed", "if not (finite(seen['speed']) and abs(seen['speed']) <= self.limits.v * 1.1):", "if False:"),
    ("backwards", "abs(seen['speed'])", "seen['speed']"),
    ("time", "if not now - goal.started <= self.limits.seconds:", "if False:"),
    ("distance", "if not seen['travelled'] - goal.travelled <= self.limits.distance:", "if False:"),
    ("end of the goal", "if self.goal and self.goal.id in self.over:", "if False:"),
    ("cancel", "clear, other), stray, why", "clear, other), set(), why"),
    ("person latches", "self.took, self.person = True, (now, v, w)", "self.person = (now, v, w)"),
    ("busy: other goal", "'busy' if self.active(now, seen) or seen", "'busy' if seen"),
    ("busy: unanswered goal", "or not self.settled() else", "else"),
    ("unanswered goal in the lease", "(active | set(self.disk) - self.over)", "active"),
    ("late goal in the lease", "(active | set(self.disk) - self.over)", "(set(self.disk) - self.over)"),
    ("unknown can mean not yet", "code == UNKNOWN and (goal_id in self.accepted or late)", "code == UNKNOWN"),
    ("unknown can mean over", "code == UNKNOWN and (goal_id in self.accepted or late)", "code == UNKNOWN and goal_id in self.accepted"),
    ("unknown after accepted", "(goal_id in self.accepted or late)", "late"),
    ("unknown: time", "self.first) > SETTLE_S", "self.first) > 0.0"),
    ("goals from before a restart", "self.sent.get(goal_id, self.first)", "self.sent.get(goal_id, -99.0)"),
    ("only two answers mean over", "if code == ENDED or", "if code in (ENDED, ACCEPTED, REJECTED) or"),
    ("server listed it as ended", "self.over |= seen['ended'] & set(self.disk)", "pass"),
    ("silent server: first goal", "seen['parts']) and now - self.since <= SETTLE_S:", "seen['parts']):"),
    ("silent server: wait", "None in (seen['active'], seen['parts']) and", "False and"),
    ("no server", "if seen['server'] is None or None", "if None"),
    ("new server is new", "if seen['server'] != self.server:", "if self.since is None:"),
    ("server changed under the goal", "if seen['server'] != goal.server:", "if False:"),
    ("id for all goals", "if not goal_id.strip('0'):", "if False:"),
    ("lost position", "if seen['lost'] is not None:", "if False:"),
    ("localisation error at the edge", "reaction(self.limits) + self.limits.error)", "reaction(self.limits))"),
    ("worst gap in the distance", "+ LEASE_S + GAP_S", "+ LEASE_S"),
    ("left-over speeds: any", "self.free, self.ended, self.moved = False, False, now", "self.free, self.ended, self.moved = False, True, now"),
    ("left-over speeds: still moving", "if not self.free and (v or w):", "if False:"),
    ("left-over speeds: zeros", "if not self.free and (v or w):", "if not self.free:"),
    ("left-over speeds: pause", "now - self.moved > INPUT_S or", "now - self.moved > 0.0 or"),
    ("left-over speeds: replaced", "now - self.other > SWITCH_S", "False"),
    ("left-over speeds: replaced at once", "now - self.other > SWITCH_S", "True"),
    ("replaced counts from the first", "(now if self.other is None else self.other) if lease.other", "now if lease.other"),
    ("left-over speeds without a take-over", "(self.free if self.lease.clear else not self.took)", "(self.free or not self.took if self.lease.clear else not self.took)"),
    ("core gone: lease", "self.lease, self.other, self.theirs, self.free, self.ended, self.moved = None, None, None, False, False, None", "self.other, self.theirs, self.free, self.ended, self.moved = None, None, False, False, None"),
    ("core gone: whose speeds", "self.lease, self.other, self.theirs, self.free, self.ended, self.moved = None, None, None, False, False, None", "self.lease = None"),
    ("stopped limiter: inputs", "self.person = self.auto = self.agent = self.way = None", "pass"),
    ("allowed period", "> GAP_S + 1e-9", "> 2 * LIMITER_S"),
    ("device that always sends zeros", "if self.idle_zeros and not v and not w:", "if False:"),
    ("enabling switch without speed", "if self.idle_zeros and not v and not w:", "if not v and not w:"),
    ("way: used", "if self.veto and not", "if False and not"),
    ("way: off", "if self.veto and not", "if not"),
    ("way: too old", "self.way[1] is True and 0 <= now - self.way[0] <= INPUT_S", "self.way[1] is True"),
    ("way: blocked", "self.way[1] is True and 0", "0"),
    ("way: unreadable", "self.way[1] is True", "self.way[1] is not False"),
    ("position: tracking", "if fix.ok is not True:", "if False:"),
    ("position: tracking unknown", "if fix.ok is not True:", "if fix.ok is False:"),
    ("position: NaN", "not finite(fix.at, *fix.pose, *fix.odom, fix.travelled, fix.blind, fix.sent)", "False"),
    ("position: budget without a correction", "if not person and min(fix.blind, fix.travelled - self.disk.get('person', -math.inf)) > self.trust.blind:", "if False:"),
    ("position: a person is a correction", "self.disk['person'] = fix.travelled", "pass"),
    ("position: a person can confirm without a correction", "self.bad(fix, person=True)", "self.bad(fix)"),
    ("position: budget after a person", "min(fix.blind, fix.travelled - self.disk.get('person', -math.inf))", "(0.0 if 'person' in self.disk else fix.blind)"),
    ("position: map", "if not bad and fix.map != self.map:", "if False:"),
    ("position: wheels disagree", "all(self.agrees(f, fix, t.jump) for f in self.known)", "True"),
    ("position: only the last one compared", "for f in self.known):", "for f in self.known[-1:]):"),
    ("position: heading", " and abs(yaw) <= self.trust.turn + slack", ""),
    ("position: heading of the odometry", "old.pose[2] - old.odom[2])", "0.0)"),
    ("position: odometry reset", "return way >= 0 and", "return"),
    ("position: error grows with the way", "slack = self.trust.drift * way", "slack = way"),
    ("position: steady", "if fix.at - self.back[0].at >= t.steady and", "if"),
    ("position: steady means without a break", "            self.back = []\n        if not bad:", "            pass\n        if not bad:"),
    ("position: came back at the right place", "if self.agrees(last, fix, self.error) and math.hypot(*jumps[:2]) <= self.error and abs(jumps[2]) <= t.turn:", "if True:"),
    ("position: small correction", "if self.agrees(last, fix, self.error)", "if self.agrees(last, fix, t.jump)"),
    ("position: repeated", "if len(self.disk['losses']) >= t.times:", "if False:"),
    ("position: lost for too long", "now - self.since > t.lost_s or not", "not"),
    ("position: moved while lost", "not bad and not 0 <= fix.travelled - last.travelled <= t.lost_m", "False"),
    ("position: lock on disk", "self.disk.setdefault('lock', why)", "self.__dict__.setdefault('x', why)"),
    ("position: lock counts", "if 'lock' in self.disk:", "if False:"),
    ("position: start without a person", "if 'fix' not in disk:", "if False:"),
    ("position: restart does not trust", "self.known, self.back, self.since = [], [], None  #", "self.known, self.back, self.since = [disk['fix']] if 'fix' in disk else [], [], None  #"),
    ("position: confirm looks at the map", "person=True) or fix.map != self.map:", "person=True):"),
    ("parts: go on", "stray |= {p for p in left if", "{p for p in left if"),
    ("parts: only ours", "left = (seen['parts'] or set()) & set(self.parts)", "left = (seen['parts'] or set()) & self.known"),
    ("parts: a person's goal", "if not active - set(self.disk) and now - self.latest", "if now - self.latest"),
    ("parts: long after", "and now - self.latest <= SETTLE_S:", "and True:"),
    ("parts: begin after the goal", "and now - self.latest <= SETTLE_S:", "and now - self.latest <= 0.0:"),
    ("parts: known ones stay whose they are", "dict.fromkeys(parts - self.known, now)", "dict.fromkeys(parts, now)"),
    ("parts: no start while one drives", "or seen['parts'] or not", "or not"),
    ("parts: no status yet", "None in (seen['active'], seen['parts'])", "seen['active'] is None"),
    ("parts: may still begin", " and now - max(self.latest, self.drove) > PART_S", ""),
    ("parts: a person's goal took it over", "if not other:", "if True:"),
    ("parts: time for a person's goal", "now - max(self.latest, self.parts[p]) > CANCEL_S", "now - self.parts[p] > CANCEL_S"),
    ("parts: seen before the person's goal", "now - max(self.latest, self.parts[p]) > CANCEL_S", "now - self.latest > CANCEL_S"),
    ("ids forgotten", "or now - self.sent.get(i, self.first) <= KEEP_S]", "or True]"),
    ("ids forgotten too early", "if i not in self.over or now", "if now"),
    ("position: jumps add up", "math.hypot(*jumps[:2]) <= self.error", "True"),
    ("position: turns add up", "abs(jumps[2]) <= t.turn", "True"),
    ("position: jumps have a direction", "[a + b for a, b in", "[abs(a) + abs(b) for a, b in"),
    ("position: the same one again", "if not self.back or fix.at > self.back[-1].at:", "if True:"),
    ("parts: block while they are left", "self.drove = now if parts & set(self.parts) else self.drove", "pass"),
    ("nobody's speeds: this late", "theirs = self.theirs is not None and now - self.theirs <= AFTER_S", "theirs = True"),
    ("nobody's speeds: end of a person's goal", "now - self.theirs <= AFTER_S", "now - self.theirs <= 0.0"),
    ("nobody's speeds: for a while", "if now - self.stray > INPUT_S:", "if False:"),
    ("nobody's speeds: not the first ones", "if now - self.stray > INPUT_S:", "if True:"),
    ("nobody's speeds: counted from the last silence", "if not (v or w) or not (self.auto and now - self.auto[0] <= INPUT_S):", "if not (v or w):"),
    ("nobody's speeds: counted from the last zero", "if not (v or w) or not (self.auto and now - self.auto[0] <= INPUT_S):", "if not (self.auto and now - self.auto[0] <= INPUT_S):"),
    ("wheels: hang", "if not bad and self.stuck(fix):", "if False:"),
    ("wheels: time to react", "if fix.at - f.at >= t.react]", "]"),
    ("wheels: slower than asked for", "< t.moved * (early", "< (early"),
    ("wheels: enough way", ">= t.push]", ">= 0.0]"),
    ("wheels: a crawl", "if fix.at - f.at <= 60.0] + [fix]", "if fix.at - f.at <= 1.0] + [fix]"),
    ("wheels: a person unlocks it", "self.known, self.past = [], []\n", "self.known = []\n"),
    ("threshold of AMCL", "Trust(jump=0.20,", "Trust(jump=0.15,"),
    ("threshold of AMCL: heading", "turn=0.20)", "turn=0.15)"),
    ("threshold of slam_toolbox", "'slam_toolbox': Trust(jump=0.10)", "'slam_toolbox': Trust(jump=0.20)"),
    ("goal without an answer", "if goal.id not in self.accepted and not now - goal.started <= SETTLE_S:", "if False:"),
    ("goal with an answer", "if goal.id not in self.accepted and not now", "if not now"),
    ("navigation: up", "        if not self.up(now, seen):\n", "        if False:\n"),
    ("navigation: up since it started", "seen['ready'] >= self.since and", ""),
    ("navigation: still up", " and now - seen['ready'] <= READY_S", ""),
    ("restart: ever", "if now - self.well <= RESTART_S:", "if True:"),
    ("restart: once for each wait", "        self.well = now  # the next", "        pass  # the next"),
    ("restart: not up", "self.up(now, seen) and (self.goal", "(self.goal"),
    ("restart: goal that does not end", "(self.goal or others or self.settled())", "True"),
    ("restart: a person's goal", "(self.goal or others or", "(self.goal or"),
    ("restart: the agent's goal", "(self.goal or others or", "(others or"),
    ("position: a few of them", " and len(self.back) >= t.fixes", ""),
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
