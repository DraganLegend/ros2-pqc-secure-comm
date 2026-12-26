"""Speeds and goal states that the real Nav2 1.3.14 sent (nav2/, recorded with nav2_loopback_sim, no SROS2) through Core and Limiter
of spec.py. At the mark a person takes over while the agent's goal drives; in kill.json bt_navigator is killed there instead. Prints
what still reaches the base. Two protections hold it back: the core waits PART_S, and the limiter waits for the end of the speeds.
`--limiter` leaves only the second one, `--v3` is the rule of the third version. Usage: python3 -B replay.py [--limiter | --v3]"""
import json
import pathlib
import sys

import spec
from spec import CORE_S, LIMITER_S, Core, Limiter, Limits, Goal

LIMITS = Limits(v=0.3, w=10.0, brake=0.5, driver=0.5, pose_age=0.5, seconds=300.0, distance=100.0, error=0.4)


SECONDS = 3.5  # the next goal of the recording starts after 4 s


class Third(Limiter):
    """The end of the agent's goal alone makes the speeds the person's; the last one is dropped."""
    def on_lease(self, now, lease, from_core):
        if lease.clear and not (self.lease and self.lease.clear):
            self.auto = None
        super().on_lease(now, lease, from_core)
        self.free = bool(self.lease and self.lease.clear)

    def on_core_gone(self):
        raise NotImplementedError


def replay(events, mark, phase, limiter, kill):
    """(speeds that passed after the mark plus one lease, time until zero after the mark, was it driving before)"""
    goal = [e[2] for e in events if e[1] == 'accepted' and e[0] < mark][-1]
    queue = [e for e in events if mark - 1 < e[0] < mark + SECONDS and (e[1] == 'cmd_vel' or e[1] == 'status')]
    core, lim = Core(LIMITS, lambda x, y, gap: True, [goal]), limiter(LIMITS.v, LIMITS.w)
    core.goal, core.sent[goal] = Goal(goal, mark - 1, 0.0, 'nav'), mark - 1
    states, paths, step, t, before, after, lim.took = {goal: 2}, {}, 0, mark - 1 + phase, False, [], False
    while t < mark + SECONDS:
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
            look = dict(server=None if gone else 'nav', active=None if gone else {g for g, s in states.items() if s in (1, 2, 3)}, estop=False,
                        ended={g for g, s in states.items() if s > 3}, lost=None, parts={g for g, s in paths.items() if s in (1, 2, 3)}, took=lim.took, link=t, pose_at=t, pose=(0.0, 0.0),
                        speed=0.0, travelled=0.0)
            lim.on_lease(t, core.tick(t, look)[0], True)
        speed = lim.output(t)
        before |= t < mark and speed != (0.0, 0.0)
        if t >= mark + CORE_S and speed != (0.0, 0.0):
            after.append((t - mark, abs(speed[0])))
        step, t = step + 1, t + LIMITER_S
    return after, before


if __name__ == '__main__':
    limiter = Third if '--v3' in sys.argv else Limiter
    if len(sys.argv) > 1:
        spec.PART_S = -1.0
    failed = 0
    for name in ('cancel-default', 'cancel-slow', 'kill'):
        events = json.loads((pathlib.Path(__file__).parent / 'nav2' / f'{name}.json').read_text())
        runs = [replay(events, e[0], k * 0.005, limiter, name == 'kill') for e in events if e[1] == 'mark' for k in range(20)]
        runs = [after for after, before in runs if before]  # it was driving, otherwise there is nothing to see
        bad = [r for r in runs if r]
        failed += len(bad) + (not runs)
        print(f'{name:15} {len(bad)} of {len(runs)} replays still move after the mark'
              + (f': up to {max(v for r in bad for _, v in r):.2f} m/s, until {max(r[-1][0] for r in bad):.2f} s' if bad else ''))
    sys.exit(bool(failed))
