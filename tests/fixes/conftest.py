import sys

import pytest
import rclpy

sys.path.insert(0, '/tests/findings')


@pytest.fixture(autouse=True)
def _ros(request, monkeypatch, tmp_path):
    monkeypatch.setenv('ROS_HOME', str(tmp_path / 'ros'))       # 時鐘狀態檔不可影響下一個測試
    if 'sros2' in request.node.fspath.basename:   # 該檔只用子行程
        yield
        return
    rclpy.init()
    yield
    rclpy.shutdown()


@pytest.fixture
def rig():
    from lib import Rig
    r = Rig()
    yield r
    r.close()
