"""The rules of the verdict, and settings that must be refused. Needs no ROS."""
import itertools

import pytest

from gate_check import Stop, judge, load


def test_blocked_needs_every_control():
    for on_twin, on_gate, ran, alive in itertools.product((True, False), repeat=4):
        verdict = judge(on_twin, on_gate, ran, alive)[0]
        assert (verdict == 'BLOCKED') == (on_twin and not on_gate and ran and alive)
        assert (verdict == 'BYPASSED') == on_gate


@pytest.mark.parametrize('text', ['', 'typo = 1\n[[way]]\nkind = "dds"', '[[way]]\nkind = "x"', '[[way]]\nkind = "dds"\nallowed = true',
                                  'domain = 1\n[[way]]\nkind = "dds"', 'max_linear = 3.0\n[[way]]\nkind = "dds"', '[[way]]\nkind = "dds"\nagnet = []'])
def test_bad_settings_are_refused(tmp_path, text):
    (tmp_path / 'c.toml').write_text(text)
    with pytest.raises(Stop):
        load(tmp_path / 'c.toml')
