"""記錄每個測試的結果與失敗型別，供 run_all.py 分類。"""
import json
import os

import pytest
import rclpy


@pytest.fixture(autouse=True)
def _ros(monkeypatch, tmp_path):
    monkeypatch.setenv('ROS_HOME', str(tmp_path / 'ros'))       # 時鐘狀態檔不可影響下一個測試
    rclpy.init()
    yield
    rclpy.shutdown()


@pytest.fixture
def rig():
    from lib import Rig
    r = Rig()
    yield r
    r.close()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    rep = (yield).get_result()
    path = os.environ.get('PQC_RESULTS')
    if not path or (rep.when != 'call' and rep.passed):
        return
    info = call.excinfo
    rec = dict(test=item.name, file=item.fspath.basename, when=rep.when, outcome=rep.outcome,
               exc=info.typename if info else None, msg=str(info.value) if info else '', sec=round(call.duration, 1))
    with open(path, 'a') as h:
        h.write(json.dumps(rec, ensure_ascii=False) + '\n')
