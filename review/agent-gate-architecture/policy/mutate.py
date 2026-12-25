"""Switch off one protection of spec.py at a time and check that a test notices. Writes no files."""
import os, pathlib, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).parent
SOURCE = (HERE / "spec.py").read_text(encoding="utf-8")
MUTANTS = [  # protection, text that occurs exactly once in spec.py, replacement
    ("unknown policy key", 'want(have <= req | set(optional.split())', 'want(True'),
    ("missing policy key", 'want(req <= have', 'want(True'),
    ("duplicate YAML key", 'want(len(names) == len(set(names))', 'want(True'),
    ("never at load", 'want(not banned(p, t)', 'want(True'),
    ("never at decision", 'if banned(policy, tool or seen):', 'if False:'),
    ("never by type", 'for k in ("name", "type") if', 'for k in ("name",) if'),
    ("hidden ROS names", r'(/[a-z][a-z0-9_]*)+', r'(/[a-z_][a-z0-9_]*)+'),
    ("finite limits", 'math.isfinite(v) and low <= v', 'low <= v'),
    ("bool in policy or state", 'return type(v) in (int, float) and', 'return isinstance(v, (int, float)) and'),
    ("every upstream field named", 'set(t["fields"]) == set(leaves)', 'set(t["fields"]) <= set(leaves)'),
    ("behavior_tree empty", '"empty": lambda v: v in ("", {}, []) and', '"empty": lambda v:'),
    ("argument only into number fields", 'leaves[path] in ("float64", "float32") and', ''),
    ("frame equals map frame", 'ok = v == policy["map"]["frame"] if', 'ok = True if'),
    ("time allowance not 0", '"positive": lambda v: type(v) is int and v > 0', '"positive": lambda v: type(v) is int'),
    ("unused argument", 'want(used == (numbers', 'want(True or used == (numbers'),
    ("reach fits guard", 'want(far <= t["guard"]["distance_m"]', 'want(True'),
    ("stream fits guard", 'lim["max"] <= t["guard"]["seconds"]', 'True'),
    ("class or area", 'want(("class" in t) != ("area" in t)', 'want(True'),
    ("fixed class not bounded", 't.get("class", "approve") in ("approve", "supervised")', 'True'),
    ("stop must exist", 'want("stop" in p["tools"] and', 'want("stop" not in p["tools"] or'),
    ("size", 'len(raw) <= MAX_BYTES', 'True'),
    ("strict UTF-8", 'raw.decode("utf-8")', 'raw.decode("utf-8", "ignore")'),
    ("deep nesting", '(ValueError, RecursionError)', 'ValueError'),
    ("duplicate JSON key", 'need(len(items) == len(dict(items))', 'need(True'),
    ("NaN literal", 'parse_constant=constant,', ''),
    ("1e999", 'need(math.isfinite(float(s))', 'need(True'),
    ("huge integer", 'need(len(s) <= 17 and abs(int(s)) <= MAX_INT', 'need(True'),
    ("envelope fields", 'need(set(req) == {', 'need(set(req) >= {"tool"} or {'),
    ("v is an int", 'type(req["v"]) is int and', ''),
    ("n is an int >= 0", 'type(req["n"]) is int and req["n"] >= 0', 'True'),
    ("session format", 'and re.fullmatch("[A-Za-z0-9_-]{1,64}", req["session"])', ''),
    ("why length", 'len(why) <= MAX_WHY', 'True'),
    ("why characters", 'need(not any(unicodedata', 'need(True or any(unicodedata'),
    ("unknown argument", 'need(set(args) == set(tool["args"])', 'need(set(args) >= set(tool["args"])'),
    ("argument for a read", 'need(req["args"] == {}', 'need(True'),
    ("bool as number", 'need(type(v) in (int, float)', 'need(isinstance(v, (int, float))'),
    ("upper limit", 'need(rule["min"] <= v <= rule["max"]', 'need(rule["min"] <= v'),
    ("lower limit", 'need(rule["min"] <= v <= rule["max"]', 'need(v <= rule["max"]'),
    ("limit by one ulp", 'v <= rule["max"], f"args', 'v <= rule["max"] + 1e-9, f"args'),
    ("minus zero", 'float(v) + 0.0', 'float(v)'),
    ("float32 towards zero", 'return near if abs(near) <= abs(v) else', 'return near if True else'),
    ("zone edge is outside", '<= gap2:', '< gap2:'),
    ("zone margin", '<= gap2:', '<= 0:'),
    ("disc of the move", 'm["margin_m"] + tool["guard"]["distance_m"]', 'm["margin_m"]'),
    ("robot in the same free zone", 'all(inside(z, *p, gap) for p in points)', 'inside(z, *points[0], gap)'),
    ("map border", 'if not inside(m["allowed"]', 'if False and not inside(m["allowed"]'),
    ("goal within guard distance", '<= tool["guard"]["distance_m"], "goal', '< math.inf, "goal'),
    ("E-stop", 'need(s.get("estop") is False', 'need(True'),
    ("E-stop unknown", 'need(s.get("estop") is False', 'need(not s.get("estop")'),
    ("operator", 'need(s.get("operator") is False', 'need(True'),
    ("foreign goal", 'need(s.get("foreign_goal") is False', 'need(True'),
    ("map id", 'need(s.get("map_id") == policy["map"]["id"]', 'need(True'),
    ("pose valid", 'need(type(pose) is tuple and len(pose) == 2 and all(map(number, pose))', 'need(True'),
    ("pose age", 'need(number(s.get("pose_age_s"), 0, p["max_pose_age_s"])', 'need(True'),
    ("position covariance", 'need(number(s.get("xy_std_m"), 0, p["max_xy_std_m"])', 'need(True'),
    ("heading covariance", 'need(number(s.get("yaw_std_rad"), 0, p["max_yaw_std_rad"])', 'need(True'),
    ("battery", 'need(number(s.get("battery"), p["min_battery"], 1)', 'need(True'),
    ("budget", 'need(approved or used + cost[k] <= w[k]', 'need(True'),
    ("only the first window", 'for w in self.windows:', 'for w in self.windows[:1]:'),
    ("one motion at a time", 'need(self.open is None', 'need(True'),
    ("bad measurement", 'v if number(v, 0) else self.open[k]', 'v'),
    ("budget after restart", '[(now, full)] if past is None', '[] if past is None'),
    ("clock went back", 'need(now >= self.last', 'need(True'),
    ("read rate", '>= interval, "rate"', '>= 0, "rate"'),
    ("topic enabled", 'need(seen["enabled"]', 'need(True'),
    ("evaluated flag", 'need(policy["evaluated"] is True', 'need(True'),
    ("stop before everything", 'if tool and tool.get("class") == "stop":', 'if tool and tool.get("class") == "stop" and not check_envelope(req) and not budget.tick(now):'),
    ("approval needed", 'if cls != "bounded" and approval is None:', 'if False:'),
    ("approval for this action", 'need(approval["digest"] == digest(action)', 'need(True'),
    ("newer Nav2 fields", 'if policy["ros"] == "lyrical" else {}', 'if False else {}'),
    ("places inside the area", 'want(inside(policy["map"]["allowed"], at[0]', 'want(True or inside(policy["map"]["allowed"], at[0]'),
    ("place has three numbers", 'len(at) == 3 and all(map(number, at))', 'True'),
    ("place is the only argument", 'want(not given or set(t["args"]) == given', 'want(True or set(t["args"]) == given'),
    ("known place", 'v in rule["place"]', 'v'),
    ("no approvals in this policy", 'need(cls == "bounded" or policy["approvals"]', 'need(True'),
    ("robot has not moved", '<= policy["preconditions"]["max_moved_since_ticket_m"]', '< math.inf'),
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
