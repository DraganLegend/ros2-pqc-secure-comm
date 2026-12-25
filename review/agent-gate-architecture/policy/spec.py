"""Executable specification of the policy step of the agent gate. Design artefact, NOT product code: no ROS, no network.

load(path) -> policy          strict; raises PolicyError
decide(policy, raw, state, budget, now, approval=None) -> Decision(cls, reason, action)
  cls: observe | bounded | approve | supervised | stop  (action is what the gate would send), never | refuse  (action is None)
  reason: ok = start now, ticket = ask a person first, approved = start now with this approval, else why not
Not here: signatures, session and counter, ticket life time, lease, log. See ../DESIGN.md.
"""
import hashlib, json, math, re, struct, unicodedata
from fnmatch import fnmatchcase
from fractions import Fraction
from typing import NamedTuple

import yaml

MAX_BYTES, MAX_WHY, MAX_INT = 4096, 200, 2**53 - 1

# Every leaf field of the ROS types that a tool may use, as in Humble and Jazzy. A field that the policy forgets is an error, because the
# zero value is often the most permissive one (time_allowance 0 = no limit, max_velocity_scaling_factor 0 = full speed).
UPSTREAM = {t: dict(f.split(":") for f in fields.split()) for t, fields in {
    "geometry_msgs/msg/Twist": "linear.x:float64 linear.y:float64 linear.z:float64 "
        "angular.x:float64 angular.y:float64 angular.z:float64",
    "nav2_msgs/action/NavigateToPose": "pose.header.stamp.sec:int pose.header.stamp.nanosec:int "
        "pose.header.frame_id:frame pose.pose.position.x:float64 pose.pose.position.y:float64 "
        "pose.pose.position.z:float64 pose.pose.orientation.x:float64 pose.pose.orientation.y:float64 "
        "pose.pose.orientation.z:float64 pose.pose.orientation.w:float64 behavior_tree:empty",
    "nav2_msgs/action/Spin": "target_yaw:float32 time_allowance.sec:positive time_allowance.nanosec:int",
    "nav2_msgs/action/BackUp": "target.x:float64 target.y:float64 target.z:float64 speed:float32 "
        "time_allowance.sec:positive time_allowance.nanosec:int",
    "control_msgs/action/GripperCommand": "command.position:float64 command.max_effort:float64",
    "moveit_msgs/action/MoveGroup": "request.workspace_parameters:empty request.start_state:empty "
        "request.goal_constraints:table request.path_constraints:empty request.trajectory_constraints:empty "
        "request.reference_trajectories:empty request.pipeline_id:empty request.planner_id:empty request.group_name:str "
        "request.num_planning_attempts:int request.allowed_planning_time:float64 "
        "request.max_velocity_scaling_factor:scale request.max_acceleration_scaling_factor:scale "
        "request.cartesian_speed_end_effector_link:empty request.max_cartesian_speed:float64 "
        "planning_options.planning_scene_diff:empty planning_options.plan_only:no planning_options.look_around:no "
        "planning_options.look_around_attempts:int planning_options.max_safe_execution_cost:float64 "
        "planning_options.replan:no planning_options.replan_attempts:int planning_options.replan_delay:float64",
}.items()}
# Kilted and Lyrical add a switch that turns the collision check of a behavior off.
LATER = {t: {"disable_collision_checks": "no"} for t in ("nav2_msgs/action/Spin", "nav2_msgs/action/BackUp")}


def leaves_of(policy, ros_type):
    return {**UPSTREAM[ros_type], **(LATER.get(ros_type, {}) if policy["ros"] == "lyrical" else {})}


class PolicyError(Exception): pass
class Refuse(Exception): pass


class Decision(NamedTuple):
    cls: str
    reason: str
    action: dict | None


# ---------------------------------------------------------------- policy

def want(ok, text):
    if not ok:
        raise PolicyError(text)


def keys(d, where, required, optional=""):
    want(type(d) is dict, f"{where}: not a mapping")
    have, req = set(d), set(required.split())
    want(req <= have, f"{where}: missing {sorted(req - have)}")
    want(have <= req | set(optional.split()), f"{where}: unknown {sorted(map(str, have - req))}")


def number(v, low=-math.inf, high=math.inf):
    """A finite int or float (bool is neither) between the limits."""
    return type(v) in (int, float) and math.isfinite(v) and low <= v <= high


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        names = [self.construct_object(k, deep=True) for k, _ in node.value]
        want(len(names) == len(set(names)), f"duplicate key, line {node.start_mark.line + 1}")
        return super().construct_mapping(node, deep)


def banned(policy, rule):
    return any(fnmatchcase(rule[k], n["match"]) for n in policy["never"] for k in ("name", "type") if k in rule)


CONST_OK = {
    "float64": number, "float32": number, "str": lambda v: type(v) is str and v != "", "no": lambda v: v is False,
    "int": lambda v: type(v) is int and v >= 0, "positive": lambda v: type(v) is int and v > 0,
    "empty": lambda v: v in ("", {}, []) and type(v) in (str, dict, list), "scale": lambda v: number(v) and 0 < v <= 1,
    "table": lambda v: False}


def polygon(p, where):
    want(type(p) is list and len(p) >= 3 and all(type(c) is list and len(c) == 2 and all(map(number, c)) for c in p),
         f"{where}: not a polygon")
    want(all(a != b for a, b in zip(p, p[1:] + p[:1])), f"{where}: same corner twice")


def check_tool(policy, name, t):
    want(re.fullmatch("[a-z_]{1,32}", str(name)), f"tool name {name!r}")
    if type(t) is dict and t.get("class") == "stop":
        keys(t, name, "class op")
        return want(t["op"] in ("stop", "cancel_own"), f"{name}: op")
    keys(t, name, "op name type args guard fields", "class area reach stream")
    want(("class" in t) != ("area" in t), f"{name}: exactly one of class, area")
    want(t.get("class", "approve") in ("approve", "supervised"), f"{name}: a fixed class is approve or supervised")
    want(t.get("area", "here") in ("here", "goal") and ("area" not in t or "map" in policy), f"{name}: area")
    want(t["type"] in UPSTREAM, f"{name}: type not known to the gate")
    keys(t["guard"], f"{name}.guard", "distance_m seconds")
    want(all(number(v, 0) for v in t["guard"].values()) and t["guard"]["seconds"] > 0, f"{name}: guard")
    want(type(t["args"]) is dict, f"{name}.args")
    given = {a for a, r in t["args"].items() if type(r) is dict and "place" in r}
    want(not given or set(t["args"]) == given and len(given) == 1 and t.get("area") == "goal", f"{name}: a place is the only argument")
    for a, r in t["args"].items():
        if a in given:
            keys(r, f"{name}.{a}", "place")
            want(type(r["place"]) is dict and r["place"], f"{name}.{a}: place")
            for spot, at in r["place"].items():
                want(type(spot) is str and type(at) is list and len(at) == 3 and all(map(number, at)), f"{name}.{a}: place {spot}")
                want(inside(policy["map"]["allowed"], at[0], at[1], policy["map"]["margin_m"]), f"{name}: {spot} is outside the allowed area")
        elif type(r) is dict and "choice" in r:
            keys(r, f"{name}.{a}", "choice")
            want(type(r["choice"]) is dict and all(type(k) is str for k in r["choice"]), f"{name}.{a}: choice")
        else:
            keys(r, f"{name}.{a}", "min max unit")  # a number without both limits is an error
            want(number(r["min"]) and number(r["max"]) and r["min"] <= r["max"], f"{name}.{a}: limits")
    leaves, used = leaves_of(policy, t["type"]), set()
    numbers = {"x", "y", "yaw"} if given else {a for a, r in t["args"].items() if "min" in r}
    want(type(t["fields"]) is dict and set(t["fields"]) == set(leaves), f"{name}: fields differ from {t['type']}")
    for path, src in t["fields"].items():
        want(type(src) is dict and len(src) == 1, f"{name}.{path}: one source")
        (kind, v), = src.items()
        if kind == "const":
            ok = v == policy["map"]["frame"] if leaves[path] == "frame" else CONST_OK[leaves[path]](v)
        else:
            used.add(v)
            ok = (kind == "choice" and leaves[path] == "table" and "choice" in t["args"].get(v, {})
                  or kind in ("arg", "half_sin", "half_cos") and leaves[path] in ("float64", "float32") and v in numbers)
        want(ok, f"{name}.{path}: {src} not allowed for a {leaves[path]} field")
    if t["op"] == "stream":
        keys(t.get("stream"), f"{name}.stream", "rate_hz seconds")
        used.add(t["stream"]["seconds"])
        lim = t["args"].get(t["stream"]["seconds"], {})
        want(number(t["stream"]["rate_hz"], 1) and 0 < lim.get("min", 0) and lim["max"] <= t["guard"]["seconds"], f"{name}: stream")
    else:
        want(t["op"] == "goal" and "stream" not in t, f"{name}: op")
    want(used == (numbers if given else set(t["args"])), f"{name}: argument is checked but not used")  # else the ticket text would mislead
    if t.get("area") == "here":
        r = t.get("reach")
        want(type(r) is list and all(a in t["args"] for a in r), f"{name}: reach")
        far = math.prod(max(abs(t["args"][a]["min"]), abs(t["args"][a]["max"])) for a in r) if r else 0
        want(far <= t["guard"]["distance_m"], f"{name}: can go farther than its guard")
    elif t.get("area") == "goal":
        want({"x", "y"} <= numbers, f"{name}: goal area needs x and y")


def check(p):
    keys(p, "policy", "version robot ros evaluated approvals budget observe tools never", "map preconditions")
    want(p["version"] == 1 and type(p["evaluated"]) is bool and type(p["robot"]) is str, "version, robot or evaluated")
    want(p["ros"] in ("humble", "jazzy", "lyrical") and type(p["approvals"]) is bool, "ros or approvals")
    want(("map" in p) == ("preconditions" in p), "map and preconditions belong together")
    want(type(p["never"]) is list and p["never"], "never: empty")
    for n in p["never"]:
        keys(n, "never", "match why")
        want(all(type(v) is str and v for v in n.values()), f"never: {n}")
    if "map" in p:
        keys(p["map"], "map", "id frame margin_m allowed free")
        want(type(p["map"]["id"]) is str and type(p["map"]["frame"]) is str and number(p["map"]["margin_m"], 0), "map")
        polygon(p["map"]["allowed"], "allowed")
        want(type(p["map"]["free"]) is dict, "free")
        for z, poly in p["map"]["free"].items():
            polygon(poly, z)
        keys(p["preconditions"], "preconditions",
             "max_pose_age_s max_xy_std_m max_yaw_std_rad min_battery max_moved_since_ticket_m")
        want(all(number(v, 0) for v in p["preconditions"].values()), "preconditions")
    want(type(p["budget"]) is list and p["budget"], "budget: empty")
    for w in p["budget"]:
        keys(w, "budget", "window_s distance_m seconds actions")
        want(all(number(v, 0) for v in w.values()) and w["window_s"] > 0, "budget")
    want(type(p["tools"]) is dict and type(p["observe"]) is dict and not set(p["tools"]) & set(p["observe"]), "tool names")
    want("stop" in p["tools"] and p["tools"]["stop"] == {"class": "stop", "op": "stop"}, "stop is missing")
    for name, o in p["observe"].items():
        keys(o, name, "name type enabled sensitive min_interval_s max_bytes")
        want(type(o["enabled"]) is bool and type(o["sensitive"]) is bool, f"{name}: enabled, sensitive")
        want(number(o["min_interval_s"], 0.01) and type(o["max_bytes"]) is int and o["max_bytes"] > 0, f"{name}: rate or size")
    for name, t in p["tools"].items():
        check_tool(p, name, t)
    for name, t in [*p["observe"].items(), *p["tools"].items()]:
        if "name" in t:
            want(re.fullmatch(r"(/[a-z][a-z0-9_]*)+", str(t["name"])) and type(t["type"]) is str, f"{name}: ROS name or type")
            want(not banned(p, t), f"{name}: {t['name']} is in never")
    return p


def parse(text):
    return check(yaml.load(text, Loader))


def load(path):
    with open(path, encoding="utf-8") as f:
        return parse(f.read())


# ---------------------------------------------------------------- request

def need(ok, reason):
    if not ok:
        raise Refuse(reason)


def pairs(items):
    need(len(items) == len(dict(items)), "json: duplicate key")
    return dict(items)


def constant(_):
    raise Refuse("json: NaN or Infinity")


def integer(s):
    need(len(s) <= 17 and abs(int(s)) <= MAX_INT, "json: integer too big")
    return int(s)


def real(s):
    need(math.isfinite(float(s)), "json: number too big")  # 1e999 is legal JSON and becomes inf
    return float(s)


def parse_json(raw):
    need(type(raw) is bytes and len(raw) <= MAX_BYTES, "size")
    try:
        req = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant,
                         parse_int=integer, parse_float=real)
    except (ValueError, RecursionError):
        raise Refuse("json") from None
    need(type(req) is dict and type(req.get("tool")) is str, "no tool")
    return req


def check_envelope(req):
    need(set(req) == {"v", "session", "n", "tool", "args", "why"}, "envelope: fields")
    need(type(req["v"]) is int and req["v"] == 1, "envelope: v")
    need(type(req["n"]) is int and req["n"] >= 0, "envelope: n")
    need(type(req["session"]) is str and re.fullmatch("[A-Za-z0-9_-]{1,64}", req["session"]), "envelope: session")
    need(type(req["args"]) is dict, "envelope: args")
    why = req["why"]  # is shown to a person: no line breaks, no invisible or direction-changing characters
    need(type(why) is str and len(why) <= MAX_WHY, "envelope: why")
    need(not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") for c in why), "envelope: why characters")


def check_args(tool, args):
    need(set(args) == set(tool["args"]), "args: unknown or missing")
    out = {}
    for name, rule in tool["args"].items():
        v = args[name]
        if "place" in rule:
            need(type(v) is str and v in rule["place"], f"args: {name}")
            out.update(zip(("x", "y", "yaw"), map(float, rule["place"][v])))
        elif "choice" in rule:
            need(type(v) is str and v in rule["choice"], f"args: {name}")
            out[name] = v
        else:
            need(type(v) in (int, float), f"args: {name} is not a number")  # bool is not in this list
            need(rule["min"] <= v <= rule["max"], f"args: {name} outside limits")
            out[name] = float(v) + 0.0  # -0.0 becomes 0.0
    return out


# ---------------------------------------------------------------- decision

def inside(poly, x, y, gap):
    """Exact. True if the point is inside and farther than gap from every edge; a point on the edge is outside."""
    x, y, gap2, odd = Fraction(x), Fraction(y), Fraction(gap) ** 2, False
    pts = [(Fraction(a), Fraction(b)) for a, b in poly]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        dx, dy = x2 - x1, y2 - y1
        t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        if (x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2 <= gap2:
            return False
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * dx / dy:
            odd = not odd
    return odd


def area_class(m, tool, a, state):
    if tool["area"] == "here":  # the whole disc the robot can reach
        points, gap = [state["pose"]], m["margin_m"] + tool["guard"]["distance_m"]
    else:  # bounded only if the robot already is in the same free zone, else the way leads through other areas
        points, gap = [(a["x"], a["y"]), state["pose"]], m["margin_m"]
    if not inside(m["allowed"], *points[0], gap):
        return "never"
    return "bounded" if any(all(inside(z, *p, gap) for p in points) for z in m["free"].values()) else "approve"


def check_state(policy, s):
    """Written so that a missing value or NaN refuses."""
    need(s.get("estop") is False, "state: E-stop")
    need(s.get("operator") is False, "state: operator in control")
    need(s.get("foreign_goal") is False, "state: somebody else's goal is active")
    if "map" in policy:
        p, pose = policy["preconditions"], s.get("pose")
        need(s.get("map_id") == policy["map"]["id"], "state: other map")
        need(type(pose) is tuple and len(pose) == 2 and all(map(number, pose)), "state: pose")
        need(number(s.get("pose_age_s"), 0, p["max_pose_age_s"]), "state: pose too old")
        need(number(s.get("xy_std_m"), 0, p["max_xy_std_m"]), "state: position uncertain")
        need(number(s.get("yaw_std_rad"), 0, p["max_yaw_std_rad"]), "state: heading uncertain")
        need(number(s.get("battery"), p["min_battery"], 1), "state: battery")


def f32(v):
    """The float32 the robot gets, rounded towards zero, so that it is never larger than what was checked."""
    bits, = struct.unpack("<I", struct.pack("<f", v))
    near, = struct.unpack("<f", struct.pack("<I", bits))
    return near if abs(near) <= abs(v) else struct.unpack("<f", struct.pack("<I", bits - 1))[0]


def build(policy, tool, a):
    fields, leaves = {}, leaves_of(policy, tool["type"])
    for path, src in tool["fields"].items():
        (kind, v), = src.items()
        if kind != "const":
            v = {"arg": lambda: a[v], "half_sin": lambda: math.sin(a[v] / 2), "half_cos": lambda: math.cos(a[v] / 2),
                 "choice": lambda: tool["args"][v]["choice"][a[v]]}[kind]()
        if leaves[path] == "float32":
            v = f32(v)
        *parents, leaf = path.split(".")
        d = fields
        for part in parents:
            d = d.setdefault(part, {})
        d[leaf] = v
    action = {"op": tool["op"], "name": tool["name"], "type": tool["type"], "fields": fields, "guard": dict(tool["guard"])}
    if tool["op"] == "stream":
        action["stream"] = {"rate_hz": tool["stream"]["rate_hz"], "seconds": a[tool["stream"]["seconds"]]}
    return action


def digest(action):
    return hashlib.sha256(json.dumps(action, sort_keys=True, allow_nan=False).encode()).hexdigest()


class Budget:
    """Sliding windows. One motion at a time: it is `open`, with its full guard reserved, until settle()."""

    def __init__(self, policy, now, past=None):
        """past = [(age in s, cost)] rebuilt from the log; None = unknown, and then every window counts as used up."""
        full = {"distance_m": math.inf, "seconds": math.inf, "actions": math.inf}
        self.windows, self.last, self.open, self.reads = policy["budget"], now, None, {}
        self.done = [(now, full)] if past is None else [(now - age, cost) for age, cost in past]

    def tick(self, now):
        need(now >= self.last, "clock went back")  # also NaN; stays refused until the gate restarts
        self.last = now

    def charge(self, now, guard, approved=False):
        need(self.open is None, "busy: one motion at a time")
        cost = {**guard, "actions": 1}
        for w in self.windows:
            for k in cost:
                used = math.fsum(c[k] for t, c in self.done if now - t < w["window_s"])
                need(approved or used + cost[k] <= w[k], f"budget: {k} in {w['window_s']:g} s")
        self.open = cost

    def settle(self, now, distance_m, seconds):
        """The motion has ended. A measurement that makes no sense leaves the reservation as it is."""
        got = {"distance_m": distance_m, "seconds": seconds, "actions": 1}
        self.done.append((now, {k: v if number(v, 0) else self.open[k] for k, v in got.items()}))
        self.open = None

    def read(self, now, name, interval):
        need(now - self.reads.get(name, -math.inf) >= interval, "rate")
        self.reads[name] = now


def decide(policy, raw, state, budget, now, approval=None):
    """approval = {"digest": digest(action), "pose": where the robot was when the ticket was made}, already verified."""
    try:
        req = parse_json(raw)
        tool = policy["tools"].get(req["tool"])
        if tool and tool.get("class") == "stop":  # before envelope, clock, budget, state: nothing may delay it
            return Decision("stop", "ok", {"op": tool["op"]})
        check_envelope(req)
        seen = policy["observe"].get(req["tool"])
        if not (tool or seen):
            return Decision("never", "not in the policy", None)
        if banned(policy, tool or seen):
            return Decision("never", "in the never list", None)
        need(policy["evaluated"] is True, "policy is marked as not evaluated")
        budget.tick(now)
        if seen:
            need(req["args"] == {}, "args: unknown or missing")
            need(seen["enabled"], "topic is not enabled")
            budget.read(now, req["tool"], seen["min_interval_s"])
            return Decision("observe", "ok", {"op": "read_latest", **{k: seen[k] for k in ("name", "type", "max_bytes")}})
        a = check_args(tool, req["args"])
        check_state(policy, state)
        cls = tool.get("class") or area_class(policy["map"], tool, a, state)
        if cls == "never":
            return Decision("never", "outside the allowed area", None)
        action = build(policy, tool, a)
        if tool.get("area") == "goal":
            need(math.dist(state["pose"], (a["x"], a["y"])) <= tool["guard"]["distance_m"], "goal is farther than the guard")
        need(cls == "bounded" or policy["approvals"], "needs an approval, and this policy has none")
        if cls != "bounded" and approval is None:
            return Decision(cls, "ticket", action)
        if cls != "bounded":
            need(approval["digest"] == digest(action), "approval is for another action")
            if "map" in policy:
                need(math.dist(state["pose"], approval["pose"]) <= policy["preconditions"]["max_moved_since_ticket_m"],
                     "robot has moved since the ticket")
        budget.charge(now, tool["guard"], approved=cls != "bounded")
        return Decision(cls, "ok" if cls == "bounded" else "approved", action)
    except Refuse as e:
        return Decision("refuse", str(e), None)
