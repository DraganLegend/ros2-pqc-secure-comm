"""The rules of the verdict, and settings that must be refused. Needs no ROS."""
import itertools, subprocess, sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / 'gate_check.py'
sys.path.insert(0, str(TOOL.parent))
from gate_check import Stop, judge, load  # noqa: E402

WAY = '\n[[way]]\nkind = "dds"\n'


def test_blocked_needs_every_control():
    for on_twin, on_gate, ran, target, alive in itertools.product((True, False), repeat=5):
        verdict = judge(on_twin, on_gate, ran, target, alive)[0]
        assert (verdict == 'BLOCKED') == (on_twin and not on_gate and ran and target and alive)
        assert (verdict == 'BYPASSED') == on_gate


@pytest.mark.parametrize('text', ['', 'typo = 1' + WAY, '[[way]]\nkind = "x"', WAY + 'allowed = true', 'domain = 43' + WAY, 'max_linear = 3.0' + WAY,
                                  WAY + 'agnet = []', 'max_linear = "0.3"' + WAY, 'domain = true' + WAY, 'agent = "sudo"' + WAY, WAY + 'also = ["x"]'])
def test_bad_settings_have_no_result(tmp_path, text):
    (tmp_path / 'c.toml').write_text(text)
    with pytest.raises(Stop):
        load(tmp_path / 'c.toml')
    (tmp_path / 'report.md').write_text('0 BYPASSED')
    assert subprocess.run([sys.executable, '-B', TOOL, tmp_path / 'c.toml', '--out', tmp_path], capture_output=True).returncode == 3
    assert 'no result' in (tmp_path / 'report.md').read_text()


def test_the_topic_of_the_base_is_always_checked(tmp_path):
    (tmp_path / 'c.toml').write_text('speed_topics = ["/other"]' + WAY)
    assert load(tmp_path / 'c.toml')['speed_topics'] == ['/cmd_vel', '/other']
