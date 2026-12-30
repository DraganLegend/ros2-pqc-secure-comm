"""The tests of the design (spec.py, test_spec.py, replay.py and nav2/, copied unchanged) against ../../limiter.py and ../../nav_core.py
in place of the classes of spec.py. Needs no ROS.

  python3 -B on_product.py pytest [OPTIONS]      python3 -B on_product.py replay [--limiter]
"""
import pathlib, runpy, sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import limiter  # noqa: E402
import nav_core  # noqa: E402
import spec  # noqa: E402

for name in ('GAP_S', 'INPUT_S', 'LEASE_S', 'SWITCH_S', 'AFTER_S'):
    assert getattr(limiter, name) == getattr(spec, name), f'{name} differs from the design'
assert limiter.PERIOD == spec.LIMITER_S
for name in ('CORE_S', 'LINK_S', 'SETTLE_S', 'PART_S', 'CANCEL_S', 'KEEP_S', 'READY_S', 'RESTART_S'):
    assert getattr(nav_core, name) == getattr(spec, name), f'{name} differs from the design'
for name in ('Core', 'Locator', 'Fix', 'Goal', 'Trust', 'TRUST', 'Limits', 'Lease', 'reaction', 'finite'):
    setattr(spec, name, getattr(nav_core, name))


class Two(limiter.Limiter):
    """The design has two axes, forward and turn; the product has six."""
    def __init__(self, v, w, navigate=True, idle_zeros=False, veto=False):
        super().__init__((v, 0.0, w), navigate, idle_zeros, veto)


def six(name):
    def call(self, now, v, w):
        getattr(limiter.Limiter, name)(self, now, (v, 0.0, 0.0, 0.0, 0.0, w))
    return call


def output(self, now):
    speed, _ = limiter.Limiter.output(self, now)
    assert len(speed) == 6 and not any(speed[1:5])
    return speed[0], speed[5]


for name in ('on_teleop', 'on_autonomy', 'on_agent'):
    setattr(Two, name, six(name))
Two.output = output
Two.hand_back = lambda self, now: limiter.Limiter.hand_back(self, now) is None
spec.Limiter = Two

if __name__ == '__main__':
    what, *sys.argv[1:] = sys.argv[1:]
    if what == 'replay':
        if '--limiter' in sys.argv:
            nav_core.PART_S = -1.0  # what replay.py does to spec.py
        runpy.run_path(str(HERE / 'replay.py'), run_name='__main__')
    else:
        import pytest
        sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', str(HERE / 'test_spec.py'), *sys.argv[1:]]))
