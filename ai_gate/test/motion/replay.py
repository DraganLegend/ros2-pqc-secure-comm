"""Speeds and goal states that the real Nav2 1.3.14 sent (nav2/, recorded with nav2_loopback_sim) through Core and Limiter of spec.py.
At the mark a person takes over while the agent's goal drives, or bt_navigator is killed. Prints what still reaches the base.

cancel-*  the agent's goal is cancelled at the mark.
goes-on   the same, but follow_path was only just asked for: it begins after the end of the goal and drives on to the place.
goes-on+N the same recording, everything of follow_path N s later, as if the host had been stopped that long. N is made up, the rest is not.
kill      bt_navigator is killed and gone at once for the core; nobody takes over.
crash     bt_navigator is killed, others go on seeing it. 5 s later there is a new one, and it has a goal of the person.
restart   the same, 12 other kills: in 6 Nav2 never came back, in 6 it sent speeds while it started again. The lifecycle manager says when all is up.

`--limiter` leaves only the rules of the limiter. `--v3`, `--v4` are the rules of older versions, as a control. `--not-up`: nobody asks
whether all of the navigation stack is up.
Usage: python3 -B replay.py [--limiter | --v3 | --v4 | --not-up]"""
import json
import math
import pathlib
import sys

import spec
from spec import CORE_S, INPUT_S, LIMITER_S, SWITCH_S, UNKNOWN, Core, Limiter, Limits, Goal

LIMITS = Limits(v=0.3, w=10.0, brake=0.5, driver=0.5, pose_age=0.5, seconds=300.0, distance=100.0, error=0.4)



class Third(Limiter):
    """The end of the agent's goal alone makes the speeds the person's; the last one is dropped."""
    def on_lease(self, now, lease, from_core):
        if lease.clear and not (self.lease and self.lease.clear):
            self.auto = None
        super().on_lease(now, lease, from_core)
        self.free = bool(self.lease and self.lease.clear)

    def release(self, now):
        pass


class Fourth(Limiter):
    """Speeds pass as the person's after a pause, also when nobody has a goal."""
    def release(self, now):
        self.moved = now if self.moved is None else self.moved
        if self.fresh(now) and self.lease.clear:
            self.free = self.free or now - self.moved > INPUT_S or self.other is not None and now - self.other > SWITCH_S


def replay(events, mark, phase, limiter, name, late=0.0, ask=True):
    """(speeds that passed after the mark plus one period, was it driving before)"""
    kill, new = name == 'kill', mark + 5.0 if name in ('crash', 'restart') else math.inf
    up = min([e[0] for e in events if e[1] == 'up' and e[0] > mark] + [mark + 50.0]) if name == 'restart' and ask else -math.inf
    end = min([e[0] for e in events if e[1] == 'accepted' and e[0] > mark] + [mark + (3.5 if kill or name.startswith('cancel') else 16.0) + late])
    if name == 'crash':  # until the agent's path is over. Seconds later Nav2 sends one speed of 0.02 m/s when it starts again, for no goal at all
        end = min(end, 1.5 + min(e[0] for e in events if e[0] > mark and e[1:3] == ['status', 'follow_path'] and not any(s < 4 for s in e[3].values())))
    begin = max(e[0] for e in events if e[1] == 'accepted' and e[0] < mark) if name in ('goes-on', 'crash', 'restart') else mark - 1
    if late:
        events = sorted((e if e[0] < mark or e[1] == 'status' and e[2] == 'navigate_to_pose' else [e[0] + late] + e[1:] for e in events if e[0] < end), key=lambda e: e[0])
        end += late
    goal = [e[2] for e in events if e[1] == 'accepted' and e[0] < mark][-1]
    queue = [e for e in events if begin - 0.1 < e[0] < end and (e[1] == 'cmd_vel' or e[1] == 'status')]
    core, lim = Core(LIMITS, lambda x, y, gap: True, [goal]), limiter(LIMITS.v, LIMITS.w)
    core.goal, core.sent[goal] = Goal(goal, begin, 0.0, 'nav'), begin
    states, paths, step, t, before, after, lim.took = {goal: 2}, {}, 0, begin + phase, False, [], False
    while t < end:
        while queue and queue[0][0] <= t:
            e = queue.pop(0)
            if e[1] == 'status' and e[2] == 'navigate_to_pose':
                states = e[3]
            elif e[1] == 'status' and limiter is not Third:
                paths = e[3]
            else:
                lim.on_autonomy(e[0], e[2], e[3])
        if t >= mark and not kill:
            lim.took = True
        if step % round(CORE_S / LIMITER_S) == 0:
            gone = kill and t >= mark
            look = dict(server=None if gone else 'nav', ready=min(t, mark) if mark < t < up else t, active=None if gone else {g for g, s in states.items() if s in (1, 2, 3)}, estop=False,
                        ended={g for g, s in states.items() if s > 3}, lost=None, parts={g for g, s in paths.items() if s in (1, 2, 3)}, took=lim.took, link=t, pose_at=t, pose=(0.0, 0.0),
                        speed=0.0, travelled=0.0)
            if t >= new:
                look.update(server='new', active={'person'}, ended=set())
            lease, asked, _ = core.tick(t, look)
            for i in asked - look['parts'] if t >= new else ():
                core.answer(t, i, UNKNOWN)
            lim.on_lease(t, lease, True)
        speed = lim.output(t)
        before |= t < mark and speed != (0.0, 0.0)
        if t >= mark + CORE_S and speed != (0.0, 0.0):
            after.append((t - mark, abs(speed[0])))
        step, t = step + 1, t + LIMITER_S
    return after, before


if __name__ == '__main__':
    limiter = Third if '--v3' in sys.argv else Fourth if '--v4' in sys.argv else Limiter
    if '--limiter' in sys.argv or '--v3' in sys.argv:
        spec.PART_S = -1.0
    failed = 0
    for name, late in (('cancel-default', 0), ('cancel-slow', 0), ('kill', 0), ('goes-on', 0), ('goes-on', 3), ('goes-on', 8), ('crash', 0), ('restart', 0)):
        events = json.loads((pathlib.Path(__file__).parent / 'nav2' / f'{name}.json').read_text())
        runs = [replay(events, e[0], k * 0.005, limiter, name, late, '--not-up' not in sys.argv) for e in events if e[1] == 'mark' for k in range(20)]
        runs = [after for after, before in runs if before or name in ('goes-on', 'crash', 'restart')]  # it was driving, otherwise there is nothing to see
        bad = [r for r in runs if r]
        failed += len(bad) + (not runs)
        print(f'{name + (f"+{late}" if late else ""):15} {len(bad)} of {len(runs)} replays still move after the mark'
              + (f': up to {max(v for r in bad for _, v in r):.2f} m/s, until {max(r[-1][0] for r in bad):.2f} s' if bad else ''))
    sys.exit(bool(failed))
