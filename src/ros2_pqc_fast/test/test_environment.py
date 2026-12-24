"""What sourcing the workspace does to ROS_LOCALHOST_ONLY, with the setup files that users source."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from ament_index_python.packages import get_package_prefix

ROS = Path(get_package_prefix('ros_environment'))
PREFIX = Path(get_package_prefix('ros2_pqc_fast'))
WORKSPACE = PREFIX if (PREFIX / 'setup.sh').exists() else PREFIX.parent  # merged or isolated install
SROS2 = 'export ROS_SECURITY_ENABLE=true ROS_SECURITY_STRATEGY='


def localhost_only(shell, before='', ros_first=True, after=''):
    lines = ['set -e', before, f'. {ROS}/setup.{shell}' if ros_first else '', f'. {WORKSPACE}/setup.{shell}', after,
             'echo "result=$ROS_LOCALHOST_ONLY"']
    result = subprocess.run([shell, '-c', '\n'.join(lines)], env={'PATH': os.defpath, 'HOME': '/tmp'},
                            capture_output=True, text=True, check=True)
    return result.stdout.split('result=')[-1].strip()


@pytest.mark.parametrize('shell', ['bash', 'sh', 'zsh'])
@pytest.mark.parametrize('ros_first', [True, False])
def test_plain_topics_stay_on_this_host_by_default(shell, ros_first):
    if not shutil.which(shell):
        pytest.skip(f'{shell} is not installed')
    assert localhost_only(shell, ros_first=ros_first) == '1'


@pytest.mark.parametrize('before, after, expected', [
    ('export ROS2_PQC_LOCAL_TOPICS=0', '', '0'),
    ('', 'export ROS_LOCALHOST_ONLY=0', '0'),
    ('export ROS_LOCALHOST_ONLY=1 ROS2_PQC_LOCAL_TOPICS=0', '', '1'),
    (SROS2 + 'Enforce', '', '0'),
    (SROS2 + 'Enforce ROS_LOCALHOST_ONLY=1', '', '1'),
    (SROS2 + 'Permissive', '', '1'),  # may fall back to plain text
    ('export ROS_LOCALHOST_ONLY=0', '', '1'),  # looks the same as the default of ROS
])
def test_ways_to_choose(before, after, expected):
    assert localhost_only('bash', before, after=after) == expected
