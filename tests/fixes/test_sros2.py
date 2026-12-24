"""SROS2 攻擊測試（P1-01、P1-15、P1-04）。同一組攻擊在未啟用與啟用安全的情況各跑一次。

攻擊者依序為：沒有憑證的節點、持有 consumer 憑證的節點。未啟用安全時攻擊必須成功，否則「被擋下」沒有意義。
受害端用 app_sig.launch.py 啟動，只看它的輸出，不依賴攻擊者的觀察。
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from lib import KEYS, STORE, WS, Proc, exe, need

KEYSTORE = '/tmp/sros2-keystore'
POLICY = WS / 'src/ros2_pqc_bringup/security/policy.xml'
HERE = Path(__file__).parent
SECURE = dict(ROS_SECURITY_KEYSTORE=KEYSTORE, ROS_SECURITY_ENABLE='true', ROS_SECURITY_STRATEGY='Enforce')


@pytest.fixture(scope='session', autouse=True)
def keystore():
    if os.path.exists(KEYSTORE):
        return
    run = lambda *a: subprocess.run(['ros2', 'security', *map(str, a)], check=True, capture_output=True)
    run('create_keystore', KEYSTORE)
    for name in ('commander', 'signer', 'verifier', 'consumer'):
        run('create_enclave', KEYSTORE, f'/ros2_pqc/{name}')
        run('create_permission', KEYSTORE, f'/ros2_pqc/{name}', POLICY)


def scenario(secure, attacker, action, seconds=6):
    """啟動完整命令路徑（10 Hz），執行攻擊，回傳下游印出的命令與攻擊者的輸出。"""
    env = SECURE if secure else {}
    old = {k: os.environ.pop(k, None) for k in SECURE}
    os.environ.update(env)
    try:
        app = Proc(['ros2', 'launch', 'ros2_pqc_bringup', 'app_sig.launch.py', f'keys_dir:={KEYS}', 'rate_hz:=10.0'])
        if attacker == 'consumer' and secure:
            extra = ['--ros-args', '--enclave', '/ros2_pqc/consumer']
        else:
            extra = []
            for k in SECURE:
                os.environ.pop(k, None)
        rogue = None
        try:
            end = time.monotonic() + 30
            while app.text().count('verified[') < 10:
                need(time.monotonic() < end and app.alive(), '合法命令沒有抵達下游：' + app.text()[-800:])
                time.sleep(0.2)
            rogue = Proc([sys.executable, HERE / 'attacker.py', action, *extra])
            time.sleep(4)                                           # 探索與攻擊開始
            before = app.text().count('verified[')
            time.sleep(seconds)
            after = app.text().count('verified[')
            need(attacker != 'consumer' or not secure or 'joined\n' in rogue.text().replace('not joined', ''),
                 '持有憑證的攻擊者沒有加入網路：' + rogue.text()[-500:])
            return dict(text=app.text(), legit=after - before, rogue=rogue.text())
        finally:
            if rogue:
                rogue.cleanup()
            app.cleanup()
    finally:
        for k, v in old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def test_robot_enclave_can_only_publish_its_own_output(monkeypatch):
    """一對多：依 docs/sros2_zh.md 修改 policy 後，robot1 的憑證不能用來輸出到 robot2。"""
    policy = Path('/tmp/robot1-policy.xml')
    text = POLICY.read_text().replace('/ros2_pqc/verifier', '/robot1/verifier')
    for topic in ('cmd_vel/verified', 'pqc/verify_event'):
        text = text.replace(f'<topic>{topic}<', f'<topic>robot1/{topic}<')
    policy.write_text(text)
    for verb, *last in (('create_enclave',), ('create_permission', policy)):
        subprocess.run(['ros2', 'security', verb, KEYSTORE, '/robot1/verifier', *map(str, last)], check=True, capture_output=True)
    for name, value in SECURE.items():
        monkeypatch.setenv(name, value)
    results = {}
    for robot in ('robot1', 'robot2'):
        p = Proc([exe('ros2_pqc_verifier', 'verifier_node'), '--ros-args', '--enclave', '/robot1/verifier',
                  '-p', f'trust_store_path:={STORE}', '-p', f'robot_id:={robot}'])
        time.sleep(5)
        results[robot] = p.alive()
        output = p.text()
        p.cleanup()
    assert results == {'robot1': True, 'robot2': False}, output[-800:]
    assert 'robot2/cmd_vel/verified' in output, output[-800:]


def linear(result):
    return set(re.findall(r'linear=\(([-\d.]+)', result['text']))


@pytest.mark.parametrize('action,mark', [('raw', '77.000'), ('verified', '88.000')])
@pytest.mark.parametrize('attacker', ['outsider', 'consumer'])
def test_p1_01_attack(action, mark, attacker):
    if attacker == 'outsider':
        need(mark in linear(scenario(False, attacker, action)), '對照：未啟用安全時攻擊應該成功')
    r = scenario(True, attacker, action)
    need('attacking' in r['rogue'] or 'error' in r['rogue'].lower(), '攻擊者沒有執行：' + r['rogue'][-500:])
    assert mark not in linear(r), '未授權命令抵達下游'
    assert r['legit'] >= 50, f"合法命令 6 s 只有 {r['legit']}/60"


@pytest.mark.parametrize('attacker', ['outsider', 'consumer'])
def test_p1_15_flood(attacker):
    if attacker == 'outsider':
        c = scenario(False, attacker, 'flood')
        need(c['legit'] < 40, f"對照：未啟用安全時灌送應造成遺失，實際 {c['legit']}/60：{c['rogue'][-400:]}")
    r = scenario(True, attacker, 'flood')
    need('attacking' in r['rogue'] or 'error' in r['rogue'].lower(), '攻擊者沒有執行：' + r['rogue'][-500:])
    assert r['legit'] >= 54, f"灌送時合法命令 6 s 只有 {r['legit']}/60"


@pytest.mark.parametrize('attacker', ['outsider', 'consumer'])
def test_p1_04_parameter_service(attacker):
    if attacker == 'outsider':
        need('answered' in scenario(False, attacker, 'param', 1)['rogue'], '對照：未啟用安全時服務應有回應')
    r = scenario(True, attacker, 'param', 1)
    assert 'answered' not in r['rogue']
