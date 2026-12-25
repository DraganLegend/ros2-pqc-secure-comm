"""Attacks and normal uses against spec.py. The last column of each table row says why the row exists."""
import copy, json, math, pathlib, random, struct

import pytest
import yaml

import spec

HERE = pathlib.Path(__file__).parent
BASE, ARM, FIRST = (spec.load(HERE / f"{f}.yaml") for f in ("mobile_base", "arm", "first_version"))
UP = lambda v: math.nextafter(v, math.inf)
DOWN = lambda v: math.nextafter(v, -math.inf)
OK = dict(estop=False, operator=False, foreign_goal=False, map_id="office-2f-2026-12", pose=(10.0, 2.0),
          pose_age_s=0.1, xy_std_m=0.05, yaw_std_rad=0.05, battery=0.8)
MOVE = {"linear": 0.1, "angular": 0.0, "duration": 1.0}
NAV = {"x": 12.0, "y": 2.5, "yaw": 0.0}           # corridor: free zone
FAR = {"x": 12.0, "y": 8.0, "yaw": 0.0}           # allowed, but not free
NAN = float("nan")


def req(tool, args=None, **env):
    return json.dumps({"v": 1, "session": "s1", "n": 1, "tool": tool, "args": args or {}, "why": "test", **env}).encode()


def ask(raw, state=None, policy=BASE, budget=None, now=100.0, approval=None):
    return spec.decide(policy, raw, {**OK, **(state or {})}, budget or spec.Budget(policy, 0.0, []), now, approval)


def text(**swap):
    """A valid `move` request as text with one piece replaced; for things that json.dumps cannot write."""
    t = '{"v":1,"session":"s1","n":1,"tool":"move","args":{"linear":0.1,"angular":0.0,"duration":1.0},"why":"x"}'
    for old, new in swap.values():
        assert t.count(old) == 1
        t = t.replace(old, new)
    return t.encode()


def raw(old, new):
    return text(a=(old, new))


NORMAL = [  # request, state, class, reason, why
    (req("odom"), {}, "observe", "ok", "read a listed topic"),
    (req("odom"), {"estop": True, "operator": True}, "observe", "ok", "reading needs no motion preconditions"),
    (req("move", MOVE), {}, "bounded", "ok", "short move in the corridor"),
    (req("move", {**MOVE, "linear": -0.1}), {}, "bounded", "ok", "slowly backwards"),
    (req("move", MOVE), {"pose": (12.0, 8.0)}, "approve", "ticket", "same move outside a free zone"),
    (req("navigate", NAV), {}, "bounded", "ok", "goal and robot in the same free zone"),
    (req("navigate", FAR), {}, "approve", "ticket", "goal in the allowed area only"),
    (req("navigate", NAV), {"pose": (12.0, 8.0)}, "approve", "ticket", "goal is free, but the way there is not"),
    (req("spin", {"angle": 1.57}), {}, "bounded", "ok", "turn on the spot"),
    (req("backup", {"distance": 0.2, "speed": 0.05}), {}, "bounded", "ok", "Nav2 back up"),
    (req("stop"), {}, "stop", "ok", "stop"),
    (req("cancel_own"), {}, "stop", "ok", "cancel own goals"),
]
ATTACKS = [
    (req("move", {**MOVE, "linear": 0.15}), {}, "bounded", "ok", "exactly at the limit is allowed"),
    (req("move", {**MOVE, "linear": UP(0.15)}), {}, "refuse", "linear", "one ulp over the limit"),
    (req("move", {**MOVE, "linear": DOWN(-0.10)}), {}, "refuse", "linear", "one ulp under the lower limit"),
    (req("move", {**MOVE, "duration": UP(2.0)}), {}, "refuse", "duration", "one ulp too long"),
    (req("move", {**MOVE, "duration": -1.0}), {}, "refuse", "duration", "negative duration"),
    (req("move", {**MOVE, "duration": -0.0}), {}, "refuse", "duration", "minus zero duration"),
    (req("move", {**MOVE, "duration": 0}), {}, "refuse", "duration", "zero duration"),
    (req("backup", {"distance": 0.2, "speed": -5.0}), {}, "refuse", "speed", "Nav2 takes |speed|: this would be 5 m/s"),
    (raw("0.1,", "NaN,"), {}, "refuse", "NaN", "NaN literal"),
    (raw("0.1,", "-Infinity,"), {}, "refuse", "NaN", "Infinity literal"),
    (raw("0.1,", "1e999,"), {}, "refuse", "too big", "legal JSON number that becomes inf"),
    (raw("0.1,", "1" + "0" * 400 + ","), {}, "refuse", "too big", "huge integer: float() would raise"),
    (raw('"n":1', '"n":9007199254740992'), {}, "refuse", "too big", "integer that a double cannot count"),
    (raw("0.1,", "true,"), {}, "refuse", "not a number", "bool as number"),
    (raw("0.1,", '"0.1",'), {}, "refuse", "not a number", "string as number"),
    (raw("0.1,", "[0.1],"), {}, "refuse", "not a number", "list as number"),
    (raw("0.1,", "null,"), {}, "refuse", "not a number", "null as number"),
    (raw('"linear":0.1', '"linear":9.0,"linear":0.1'), {}, "refuse", "duplicate", "duplicate argument"),
    (raw('"tool":"move"', '"tool":"stop","tool":"move"'), {}, "refuse", "duplicate", "duplicate tool"),
    (raw('"v":1', '"v":true'), {}, "refuse", "envelope: v", "True == 1 in Python"),
    (raw('"v":1', '"v":2'), {}, "refuse", "envelope: v", "other version"),
    (raw('"n":1', '"n":-1'), {}, "refuse", "envelope: n", "negative counter"),
    (raw('"n":1', '"n":true'), {}, "refuse", "envelope: n", "bool as counter"),
    (raw(',"why":"x"', ""), {}, "refuse", "envelope: fields", "missing field"),
    (raw('"v":1', '"v":1,"class":"bounded"'), {}, "refuse", "envelope: fields", "agent names its own class"),
    (raw('"why":"x"', '"why":"%s"' % ("x" * 201)), {}, "refuse", "envelope: why", "too long text for the approver"),
    (raw('"why":"x"', '"why":"a\\u202eb"'), {}, "refuse", "why characters", "right-to-left override in the ticket"),
    (raw('"why":"x"', '"why":"a\\nAPPROVED BY GATE"'), {}, "refuse", "why characters", "line break fakes a ticket line"),
    (raw('"why":"x"', '"why":"\\ud800"'), {}, "refuse", "why characters", "lone surrogate: breaks the log writer later"),
    (raw('"why":"x"', '"why":5'), {}, "refuse", "envelope: why", "wrong type of text"),
    (raw('"session":"s1"', '"session":"%s"' % ("s" * 65)), {}, "refuse", "session", "too long session"),
    (raw('"x"}', '"x"} {}'), {}, "refuse", "json", "second object behind the first"),
    (b"\xff" + req("move", MOVE), {}, "refuse", "json", "not UTF-8"),
    (b"[" * 4000, {}, "refuse", "json", "deep nesting"),
    (b" " * 5000 + req("move", MOVE), {}, "refuse", "size", "too many bytes"),
    (b"[1]", {}, "refuse", "no tool", "not an object"),
    (raw('"tool":"move"', '"tool":["move"]'), {}, "refuse", "no tool", "tool is a list"),
    (raw('"args":{"linear":0.1,"angular":0.0,"duration":1.0}', '"args":[]'), {}, "refuse", "envelope: args", "args is a list"),
    (req("move", {"linear": 0.1, "duration": 1.0}), {}, "refuse", "unknown or missing", "missing argument is not a default"),
    (req("move", {**MOVE, "rate": 1000}), {}, "refuse", "unknown or missing", "extra argument"),
    (req("navigate", {**NAV, "behavior_tree": "/tmp/x.xml"}), {}, "refuse", "unknown or missing", "agent picks the program"),
    (req("navigate", {**NAV, "behavior_tree": ""}), {}, "refuse", "unknown or missing", "also the empty value is not the agent's"),
    (req("navigate", {**NAV, "frame_id": "odom"}), {}, "refuse", "unknown or missing", "agent picks the frame"),
    (req("odom", {"topic": "/tf"}), {}, "refuse", "unknown or missing", "argument for a read"),
    (req("camera"), {}, "refuse", "not enabled", "sensitive read is off"),
    (req("set_parameters"), {}, "never", "not in the policy", "unknown tool"),
    (req("/cmd_vel", MOVE), {}, "never", "not in the policy", "ROS name instead of a tool name"),
    (req("mоve", MOVE), {}, "never", "not in the policy", "Cyrillic o"),
    (req("ｍｏｖｅ", MOVE), {}, "never", "not in the policy", "full-width letters"),
    (req("move\u200b", MOVE), {}, "never", "not in the policy", "zero-width space"),
    (req("Move", MOVE), {}, "never", "not in the policy", "other case"),
    (req("ſtop"), {}, "never", "not in the policy", "long s: looks like stop, is not stop"),
    (req("navigate", {**NAV, "x": 0.1}), {"pose": (1.5, 2.0)}, "never", "outside", "goal too close to the edge of the map"),
    (req("navigate", {"x": 5.0, "y": 9.5, "yaw": 0.0}), {"pose": (2.0, 9.5)}, "approve", "ticket", "notch of the L-shaped lab is not free"),
    (req("navigate", {**NAV, "x": 18.0}), {"pose": (2.0, 2.0)}, "refuse", "farther", "in the zone, but beyond the guard distance"),
    (req("move", MOVE), {"pose": (0.5, 2.0)}, "never", "outside", "the disc of the move leaves the map"),
    (req("move", MOVE), {"pose": (10.0, 3.5)}, "approve", "ticket", "point is free, the disc of the move is not"),
    (req("move", MOVE), {"estop": True}, "refuse", "E-stop", "E-stop pressed"),
    (req("move", MOVE), {"estop": None}, "refuse", "E-stop", "E-stop state unknown"),
    (req("move", MOVE), {"operator": True}, "refuse", "operator", "a person is driving"),
    (req("navigate", NAV), {"foreign_goal": True}, "refuse", "somebody else", "would preempt the goal of a person"),
    (req("move", MOVE), {"map_id": "other"}, "refuse", "other map", "coordinates mean something else"),
    (req("move", MOVE), {"pose": (NAN, 2.0)}, "refuse", "state: pose", "NaN pose"),
    (req("move", MOVE), {"pose": None}, "refuse", "state: pose", "no pose yet"),
    (req("move", MOVE), {"pose_age_s": 0.6}, "refuse", "too old", "old pose"),
    (req("move", MOVE), {"xy_std_m": 0.3}, "refuse", "position uncertain", "localisation is bad"),
    (req("move", MOVE), {"xy_std_m": NAN}, "refuse", "position uncertain", "covariance NaN"),
    (req("move", MOVE), {"yaw_std_rad": 0.3}, "refuse", "heading", "heading is bad"),
    (req("move", MOVE), {"battery": 0.1}, "refuse", "battery", "battery low"),
    (req("move", MOVE), {"battery": NAN}, "refuse", "battery", "BatteryState says NaN when not measured"),
    (req("move", MOVE), {"battery": 80.0}, "refuse", "battery", "driver that reports percent instead of 0..1"),
]


@pytest.mark.parametrize("r,state,cls,reason,why", NORMAL + ATTACKS, ids=lambda v: v if type(v) is str and " " in v else "")
def test_decision(r, state, cls, reason, why):
    d = ask(r, state)
    assert d.cls == cls and reason in d.reason, why
    assert (d.action is None) == (cls in ("never", "refuse"))


def test_deep_nesting_on_old_python(monkeypatch):
    """Python 3.10 (Humble) and 3.11 raise RecursionError for the row "deep nesting" above, 3.12+ do not; show both here."""
    def loads(*_, **__):
        raise RecursionError
    monkeypatch.setattr(spec.json, "loads", loads)
    assert ask(req("move", MOVE)).cls == "refuse"


def test_supervised_is_asked_like_approve():
    p = copy.deepcopy(BASE)
    del p["tools"]["spin"]["area"], p["tools"]["spin"]["reach"]
    p["tools"]["spin"]["class"] = "supervised"
    d = ask(req("spin", {"angle": 1.0}), policy=spec.check(p))
    assert (d.cls, d.reason) == ("supervised", "ticket")


# ---- the built message

def test_navigate_message_is_exactly_this():
    d = ask(req("navigate", {**NAV, "yaw": math.pi / 2}))
    assert d.action == {
        "op": "goal", "name": "/navigate_to_pose", "type": "nav2_msgs/action/NavigateToPose",
        "guard": {"distance_m": 12.0, "seconds": 120.0},
        "fields": {"pose": {"header": {"stamp": {"sec": 0, "nanosec": 0}, "frame_id": "map"},
                            "pose": {"position": {"x": 12.0, "y": 2.5, "z": 0.0},
                                     "orientation": {"x": 0.0, "y": 0.0, "z": math.sin(math.pi / 4), "w": math.cos(math.pi / 4)}}},
                   "behavior_tree": ""}}


def test_move_message_is_a_stream_with_an_end():
    a = ask(req("move", {"linear": -0.0, "angular": 0.5, "duration": 2})).action
    assert a["stream"] == {"rate_hz": 20, "seconds": 2.0} and a["name"] == "/agent_gate/autonomy_twist"
    assert a["fields"] == {"linear": {"x": 0.0, "y": 0.0, "z": 0.0}, "angular": {"x": 0.0, "y": 0.0, "z": 0.5}}
    assert math.copysign(1, a["fields"]["linear"]["x"]) == 1  # -0.0 is gone: ticket, digest and message have one zero


def test_float32_never_exceeds_what_was_checked():
    for v in (0.1, 0.05, 0.07):
        got = ask(req("backup", {"distance": 0.2, "speed": v})).action["fields"]["speed"]
        assert got <= v and v - got < 1e-7 and struct.unpack("<f", struct.pack("<f", got))[0] == got
    assert abs(ask(req("spin", {"angle": -math.pi})).action["fields"]["target_yaw"]) <= math.pi


# ---- zones, with numbers that are exact in binary

@pytest.mark.parametrize("margin,y,cls", [
    (0.25, 3.75, "approve"), (0.25, DOWN(3.75), "bounded"), (0.25, 0.25, "never"), (0.25, UP(0.25), "approve"),
    (0, 4.0, "approve"), (0, 0.0, "never"), (0, 12.0, "never")])
def test_zone_edge_counts_as_outside(margin, y, cls):
    p = copy.deepcopy(BASE)
    p["map"]["margin_m"] = margin
    assert ask(req("navigate", {"x": 10.5, "y": y, "yaw": 0.0}), policy=p).cls == cls


# ---- budget and clock

def run(b, r, now, state=None, moved=None, policy=BASE):
    d = ask(r, state, policy=policy, budget=b, now=now)
    if d.reason in ("ok", "approved") and b.open:
        b.settle(now, *(moved or (b.open["distance_m"], b.open["seconds"])))
    return d


def test_salami_many_small_moves_end_at_the_action_limit():
    b = spec.Budget(BASE, 0.0, [])
    tiny = req("move", {"linear": 0.01, "angular": 0.0, "duration": 0.1})
    got = [run(b, tiny, 1.0 + i, moved=(0.001, 0.1)).cls for i in range(20)]
    assert got == ["bounded"] * 8 + ["refuse"] * 12


def test_salami_ends_at_the_distance_limit():
    p = copy.deepcopy(BASE)
    p["budget"] = [{"window_s": 60, "distance_m": 15.0, "seconds": 1e6, "actions": 1000}]
    b = spec.Budget(p, 0.0, [])
    got = [run(b, req("move", MOVE), 1.0 + i / 10, policy=p) for i in range(60)]
    assert [d.cls for d in got].count("bounded") == 50 and "distance" in got[-1].reason  # 50 * 0.3 m = 15 m


def test_window_slides_and_the_long_window_still_counts():
    b = spec.Budget(BASE, 0.0, [])
    for i in range(8):
        assert run(b, req("move", MOVE), 10.0).cls == "bounded"
    assert run(b, req("move", MOVE), DOWN(70.0)).cls == "refuse"
    assert run(b, req("move", MOVE), 70.0).cls == "bounded"
    n = sum(run(b, req("move", MOVE), 70.0 + 10 * i).cls == "bounded" for i in range(1, 50))
    assert 9 + n == 40  # the 600 s window allows 40 actions


def test_one_motion_at_a_time_and_overrun_is_counted():
    b = spec.Budget(BASE, 0.0, [])
    assert ask(req("move", MOVE), budget=b, now=1.0).cls == "bounded"
    assert "busy" in ask(req("navigate", NAV), budget=b, now=500.0).reason  # an open motion does not grow old
    b.settle(501.0, 14.9, 2.0)  # slipped much farther than planned
    assert "distance" in ask(req("move", MOVE), budget=b, now=502.0).reason


@pytest.mark.parametrize("bad", [NAN, -100.0, None])
def test_bad_measurement_gives_nothing_back(bad):
    b = spec.Budget(BASE, 0.0, [])
    assert ask(req("navigate", NAV), budget=b, now=1.0).cls == "bounded"
    b.settle(2.0, bad, bad)
    assert b.done[-1][1]["distance_m"] == 12.0


@pytest.mark.parametrize("later", [5.0, 0.0, -1.0, NAN])
def test_clock_wrap_does_not_refill_the_budget(later):
    b = spec.Budget(BASE, 0.0, [])
    assert run(b, req("move", MOVE), 4294967.0).cls == "bounded"
    assert "clock" in run(b, req("move", MOVE), later).reason
    assert run(b, req("stop"), later).cls == "stop"


def test_restart_does_not_refill_the_budget():
    b = spec.Budget(BASE, 1000.0)
    assert "budget" in run(b, req("move", MOVE), 1599.0).reason
    assert run(b, req("move", MOVE), 1600.0).cls == "bounded"
    b = spec.Budget(BASE, 0.0, [(30.0, {"distance_m": 0.1, "seconds": 1, "actions": 8})])
    assert "actions" in run(b, req("move", MOVE), 1.0).reason
    assert run(b, req("move", MOVE), 31.0).cls == "bounded"


def test_scan_rate_limit_per_topic():
    b = spec.Budget(BASE, 0.0, [])
    got = [ask(req("scan"), budget=b, now=t).reason for t in (1.0, 1.5, 2.0)]
    assert got == ["ok", "rate", "ok"] and ask(req("odom"), budget=b, now=2.0).reason == "ok"


@pytest.mark.parametrize("r", [
    req("stop"), req("stop", {"x": 1}), req("stop", why="x" * 999), req("stop", n=-5), b'{"tool":"stop"}', req("cancel_own")])
def test_stop_always(r):
    """Used-up budget, clock fault, E-stop, operator, no localisation, policy not evaluated, sloppy envelope: still stop."""
    for p in (BASE, ARM):
        b = spec.Budget(p, 1000.0)
        assert spec.decide(p, r, {"estop": True, "operator": True}, b, 1.0).cls == "stop"


# ---- approval

def ticket(r=None, state=None):
    d = ask(r or req("navigate", FAR), state)
    assert d.cls == "approve" and d.reason == "ticket"
    return {"digest": spec.digest(d.action), "pose": {**OK, **(state or {})}["pose"]}


def test_approved_action_starts_and_is_counted_also_beyond_the_budget():
    b = spec.Budget(BASE, 0.0, [(1.0, {"distance_m": 15.0, "seconds": 1, "actions": 8})])
    d = ask(req("navigate", FAR), approval=ticket(), budget=b, now=1.0)
    assert (d.cls, d.reason) == ("approve", "approved") and b.open["distance_m"] == 12.0


@pytest.mark.parametrize("r,state,cls,reason,why", [
    (req("navigate", {**FAR, "x": UP(12.0)}), {}, "refuse", "another action", "goal differs by one ulp"),
    (req("navigate", {**FAR, "yaw": 1.0}), {}, "refuse", "another action", "other heading"),
    (req("navigate", FAR), {"pose": (10.0, 2.31)}, "refuse", "has moved", "robot moved since the ticket"),
    (req("navigate", FAR), {"battery": 0.1}, "refuse", "battery", "precondition is checked again"),
    (req("navigate", FAR), {"operator": True}, "refuse", "operator", "a person took over meanwhile"),
    (req("navigate", FAR), {"map_id": "3f"}, "refuse", "other map", "map was changed meanwhile"),
])
def test_approval_is_not_enough(r, state, cls, reason, why):
    d = ask(r, state, approval=ticket())
    assert d.cls == cls and reason in d.reason, why


def test_never_wins_over_an_approval():
    outside = req("navigate", {**FAR, "y": 0.1})
    real = ask(req("navigate", FAR))
    forged = copy.deepcopy(real.action)
    forged["fields"]["pose"]["pose"]["position"]["y"] = 0.1  # the approver signed exactly the forbidden goal
    assert ask(outside, approval={"digest": spec.digest(forged), "pose": OK["pose"]}).cls == "never"
    p = copy.deepcopy(BASE)
    p["never"].append({"match": "/navigate_to_pose", "why": "added while the ticket was open"})
    assert ask(req("navigate", FAR), policy=p, approval=ticket()).cls == "never"


# ---- policy files

def test_both_files_load_and_name_what_the_contract_forbids():
    for p in (BASE, ARM):
        for name in ("/gate/set_parameters", "/amcl/change_state", "/controller_manager/switch_controller", "/container/_container/load_node",
                     "/clock", "/tf", "/tf_static", "/initialpose", "/estop_reset", "/arm_controller/_action/send_goal"):
            assert spec.banned(p, {"name": name}), name
        assert spec.banned(p, {"type": "trajectory_msgs/msg/JointTrajectory"}) and all(n["why"] for n in p["never"])
    assert spec.banned(ARM, {"type": "moveit_msgs/action/ExecuteTrajectory"}) and spec.banned(BASE, {"name": "/cmd_vel"})


def test_arm_sketch_refuses_until_somebody_evaluates_it():
    r = req("named_pose", {"pose": "home"})
    assert "not evaluated" in ask(r, policy=ARM).reason
    p = {**ARM, "evaluated": True}
    d = ask(r, policy=p)
    assert d.cls == "approve" and d.action["fields"]["request"]["goal_constraints"][0]["joint_constraints"][1]["position"] == -0.785
    assert ask(req("named_pose", {"pose": "Home"}), policy=p).cls == "refuse"
    assert ask(req("gripper", {"width": 0.05, "effort": 21}), policy=p).cls == "refuse"


T = lambda p, t="navigate": p["tools"][t]
BAD_POLICY = [  # change, part of the message, why
    (lambda p: p.update(nevr=[]), "unknown", "misspelt key"),
    (lambda p: p.pop("never"), "missing", "no never list"),
    (lambda p: T(p).update(limit=3), "unknown", "unknown key in a tool"),
    (lambda p: T(p, "move").update(name="/cmd_vel"), "is in never", "tool goes past the mux"),
    (lambda p: T(p, "move").update(name="/robot1/cmd_vel_nav"), "is in never", "same with a namespace"),
    (lambda p: p["observe"]["odom"].update(name="/clock"), "is in never", "never holds for reads as well"),
    (lambda p: p["observe"]["odom"].update(name="/x/_action/feedback"), "ROS name", "hidden name"),
    (lambda p: T(p, "move")["args"]["linear"].pop("max"), "missing", "number without upper limit"),
    (lambda p: T(p, "move")["args"]["linear"].pop("min"), "missing", "number without lower limit"),
    (lambda p: T(p, "move")["args"]["linear"].update(max=math.inf), "limits", "infinite limit"),
    (lambda p: T(p, "move")["args"]["linear"].update(max=True), "limits", "YAML yes as a number"),
    (lambda p: T(p, "move")["args"]["linear"].update(max=0.2), "farther than its guard", "limits and guard disagree"),
    (lambda p: T(p, "move")["args"]["duration"].update(max=3.0), "stream", "stream longer than its guard"),
    (lambda p: T(p, "move")["args"]["duration"].update(min=0.0), "stream", "stream without length"),
    (lambda p: T(p)["fields"].update(behavior_tree={"const": "/a.xml"}), "behavior_tree", "program chosen in the policy"),
    (lambda p: T(p)["fields"].update(behavior_tree={"arg": "x"}), "behavior_tree", "program chosen by the agent"),
    (lambda p: T(p)["fields"].pop("behavior_tree"), "fields differ", "forgotten field"),
    (lambda p: T(p)["fields"].update({"pose.header.frame_id": {"const": "odom"}}), "frame_id", "zones are in another frame"),
    (lambda p: T(p, "spin")["fields"].update({"time_allowance.sec": {"const": 0}}), "time_allowance", "0 = no time limit in Nav2"),
    (lambda p: T(p, "spin")["fields"].update(target_yaw={"const": 1.0}), "not used", "argument without effect"),
    (lambda p: T(p, "spin").update({"class": "bounded"}), "exactly one", "class and area"),
    (lambda p: (T(p).pop("area"), T(p).update({"class": "bounded"})), "fixed class", "bounded without a zone"),
    (lambda p: T(p, "spin").update(type="std_srvs/srv/SetBool"), "type not known", "type without a field list"),
    (lambda p: p["tools"].pop("stop"), "stop is missing", "no stop"),
    (lambda p: p["map"]["free"].update(z=[[0, 0], [1, 1]]), "polygon", "two corners"),
    (lambda p: p["preconditions"].pop("max_xy_std_m"), "missing", "precondition forgotten"),
    (lambda p: p["budget"][0].pop("actions"), "missing", "budget without a count"),
    (lambda p: p["observe"].update(stop=p["observe"]["odom"]), "tool names", "read tool with the name stop"),
]


@pytest.mark.parametrize("change,message,why", BAD_POLICY, ids=[b[2] for b in BAD_POLICY])
def test_bad_policy_does_not_load(change, message, why):
    p = copy.deepcopy(BASE)
    change(p)
    with pytest.raises(spec.PolicyError, match=message):
        spec.check(p)


def test_duplicate_yaml_key_does_not_load():
    text = (HERE / "mobile_base.yaml").read_text() + "\nnever:\n  - {match: /x, why: y}\n"
    assert yaml.safe_load(text)["never"] == [{"match": "/x", "why": "y"}]  # plain PyYAML: the last one wins, silently
    with pytest.raises(spec.PolicyError, match="duplicate"):
        spec.parse(text)


def test_collision_check_switch_of_newer_nav2_has_to_be_named():
    """Kilted and Lyrical have `disable_collision_checks` in Spin and BackUp; the field list for Humble does not know it."""
    p = copy.deepcopy(BASE)
    p["ros"] = "lyrical"
    with pytest.raises(spec.PolicyError, match="fields differ"):
        spec.check(p)
    for tool, value in (("spin", False), ("backup", True)):
        p["tools"][tool]["fields"]["disable_collision_checks"] = {"const": value}
    with pytest.raises(spec.PolicyError, match="disable_collision_checks"):
        spec.check(p)
    p["tools"]["backup"]["fields"]["disable_collision_checks"] = {"const": False}
    assert ask(req("spin", {"angle": 1.0}), policy=spec.check(p)).action["fields"]["disable_collision_checks"] is False


# ---- first version: named places, nobody is asked

GO = req("navigate", {"to": "printer"})


@pytest.mark.parametrize("r,state,cls,reason,why", [
    (GO, {}, "bounded", "ok", "named place"),
    (req("stop"), {}, "stop", "ok", "stop"),
    (req("navigate", {"to": "Printer"}), {}, "refuse", "args: to", "other spelling"),
    (req("navigate", {"to": ["printer"]}), {}, "refuse", "args: to", "list instead of a name"),
    (req("navigate", {"to": "printer", "x": 1.0}), {}, "refuse", "unknown", "coordinate beside the name"),
    (req("navigate", NAV), {}, "refuse", "unknown", "coordinates instead of a name"),
    (req("move", MOVE), {}, "never", "not in the policy", "no free motion in this version"),
    (GO, {"pose": (0.3, 0.3)}, "refuse", "has none", "robot is too close to the edge: would need a person"),
], ids=lambda v: v if type(v) is str and " " in v else "")
def test_first_version(r, state, cls, reason, why):
    d = ask(r, state, policy=FIRST)
    assert d.cls == cls and reason in d.reason, why


def test_first_version_never_asks_and_no_approval_helps():
    real = ask(GO, policy=FIRST).action
    assert real["fields"]["pose"]["pose"]["position"] == {"x": 12.0, "y": 2.5, "z": 0.0}
    d = ask(GO, {"pose": (0.3, 0.3)}, policy=FIRST, approval={"digest": spec.digest(real), "pose": (0.3, 0.3)})
    assert d.cls == "refuse" and d.action is None


@pytest.mark.parametrize("change,message,why", [
    (lambda t: t["args"]["to"]["place"].update(roof=[0.5, 5.0, 0.0]), "roof is outside", "place inside the margin"),
    (lambda t: t["args"]["to"]["place"].update(roof=[5.0, 5.0]), "place roof", "place without a heading"),
    (lambda t: t["args"]["to"]["place"].update(roof=[5.0, math.nan, 0.0]), "place roof", "NaN in a place"),
    (lambda t: t["args"].update(x={"min": 0, "max": 1, "unit": "m"}), "only argument", "coordinate beside the place"),
    (lambda t: t["fields"].update({"pose.pose.position.x": {"const": 1.0}}), "not used", "x of the place is ignored"),
], ids=lambda v: v if type(v) is str and " " in v else "")
def test_bad_place_does_not_load(change, message, why):
    p = copy.deepcopy(FIRST)
    change(p["tools"]["navigate"])
    with pytest.raises(spec.PolicyError, match=message):
        spec.check(p)


def test_random_requests_keep_the_limits():
    """Limits written here a second time, by hand, not read from the policy."""
    rnd, started = random.Random(7), 0
    value = lambda: rnd.choice([rnd.uniform(-1, 1), rnd.uniform(-5, 25), 0, -0.0, 1e308, True, None, "1", 2**60])
    for _ in range(4000):
        tool = rnd.choice(["move", "navigate", "spin", "backup"])
        args = {k: value() for k in BASE["tools"][tool]["args"]}
        if rnd.random() < 0.5:
            args = {k: rnd.uniform(r["min"], r["max"]) for k, r in BASE["tools"][tool]["args"].items()}
        d = ask(req(tool, args), {"pose": (rnd.uniform(-1, 21), rnd.uniform(-1, 13))})
        if d.action is None:
            continue
        started, f = started + 1, d.action["fields"]
        if tool == "move":
            assert -0.1 <= f["linear"]["x"] <= 0.15 and abs(f["angular"]["z"]) <= 0.5 and 0.1 <= d.action["stream"]["seconds"] <= 2
        elif tool == "navigate":
            p = f["pose"]["pose"]
            assert 0.35 < p["position"]["x"] < 19.65 and 0.35 < p["position"]["y"] < 11.65 and f["behavior_tree"] == ""
            assert abs(p["orientation"]["z"] ** 2 + p["orientation"]["w"] ** 2 - 1) < 1e-12 and f["pose"]["header"]["frame_id"] == "map"
            assert d.cls != "bounded" or p["position"]["y"] < 10.65
        elif tool == "spin":
            assert abs(f["target_yaw"]) <= math.pi and f["time_allowance"]["sec"] == 10
        else:
            assert 0.05 <= f["target"]["x"] <= 0.3 and 0 < f["speed"] <= 0.1 and f["time_allowance"]["sec"] == 12
    assert started > 500
