"""修正時採用的規則，以產品執行檔驗證。與 test_rules.py 分開，避免行程內節點留在同一個 domain。"""
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from geometry_msgs.msg import Twist
from lib import need, tmpdir, twist
from ros2_pqc_interfaces.msg import VerificationEvent


# ---------- P1-04、P1-01、P1-28：產品執行檔 ----------

def test_parameters_are_fixed_on_both_nodes(rig):
    rig.chain_up()
    for node, name, value in (('ros2_pqc_signer', 'ttl_ms', 60000), ('ros2_pqc_signer', 'use_sim_time', True),
                              ('ros2_pqc_verifier', 'max_future_skew_ms', 10**6), ('ros2_pqc_verifier', 'use_sim_time', True)):
        assert not rig.set_param(node, name, value), f'{node} 接受了 {name}'


def test_second_publisher_on_verified_is_reported(rig):
    v = rig.verifier()
    rig.verifier_up()
    rig.spin(1.5)
    assert 'publishers on /cmd_vel/verified' not in v.text()
    rig.n.create_publisher(Twist, '/cmd_vel/verified', 10)
    assert rig.until(lambda: '2 publishers on /cmd_vel/verified' in v.text(), 5), v.text()[-500:]


def test_group_reaches_each_robot_once_and_only_duplicates_are_reported(rig):
    """一個群組 signer、兩台機器人；之後 robot1 意外多開一個 verifier。"""
    got = {r: [] for r in ('robot1', 'robot2')}
    events = {r: [] for r in got}
    for r in got:
        rig.n.create_subscription(Twist, f'/{r}/cmd_vel/verified', got[r].append, 100)
        rig.n.create_subscription(VerificationEvent, f'/{r}/pqc/verify_event', events[r].append, 100)
    robots = {r: rig.verifier(command_scope='fleet', robot_id=r) for r in got}
    rig.signer(command_scope='fleet')

    def warmed():
        rig.raw.publish(twist(-1))
        rig.spin(0.1)
        return all(got.values())
    need(rig.until(warmed, 20), '兩台機器人沒有都收到命令')

    def send(first):
        rig.spin(1.5)
        for i in range(10):
            rig.raw.publish(twist(first + i))
            rig.spin(0.05)
        rig.spin(1)
        return {r: [m.linear.x for m in got[r] if m.linear.x >= first] for r in got}

    each = [float(i) for i in range(10)]
    assert send(0) == {'robot1': each, 'robot2': each}
    assert all(events.values()) and not rig.verified             # 沒有命令進入共用的 topic
    assert not any('publishers on' in p.text() for p in robots.values())

    rig.verifier(command_scope='fleet', robot_id='robot1')
    assert rig.until(lambda: '2 publishers on /robot1/cmd_vel/verified' in robots['robot1'].text(), 20)

    def duplicated(x=iter(range(-1000, 0))):                     # signer 可能較晚才發現新的 verifier
        value = float(next(x))
        rig.raw.publish(twist(value))
        rig.spin(0.3)
        return [m.linear.x for m in got['robot1']].count(value) == 2
    need(rig.until(duplicated, 20), '重複的 verifier 沒有開始運作')
    after = send(100)
    assert len(after['robot1']) == 20 and len(after['robot2']) == 10      # 只報錯，不停止
    assert 'publishers on' not in robots['robot2'].text()


# ---------- P1-31：signer 重生 ----------

def test_stopping_the_launch_does_not_respawn_the_signer(rig):
    from lib import KEYS
    p = rig.run(['ros2', 'launch', 'ros2_pqc_bringup', 'app_sig.launch.py', f'keys_dir:={KEYS}', 'rate_hz:=10.0'])
    need(rig.until(lambda: len(rig.verified) >= 5, 30), 'launch 後沒有 verified 命令')
    assert p.kill(signal.SIGINT) == 0, p.text()[-500:]
    rig.spin(2)                                                  # 重生要等 1 s
    # 直接看行程：被中斷的節點可能沒有向 DDS 登出，topic 上的發佈者數量要到租約逾時才會更新
    assert subprocess.run(['pgrep', '-f', 'signer_node'], capture_output=True, text=True).stdout == ''
    assert p.text().count('Private key loaded') == 1


# ---------- N-01：閒置時的 SIGTERM ----------

IDLE_NODE = """
import rclpy
from geometry_msgs.msg import Twist
rclpy.init()
node = rclpy.create_node('plain')
node.create_subscription(Twist, '/cmd_vel/raw', print, 10)
rclpy.spin(node)
"""


def stops_on_sigterm(rig, monkeypatch, start):
    """關閉競爭必定發生時，閒置節點能否在 5 s 內結束。回傳離開碼；沒有結束則為 None。"""
    shim = tmpdir() / 'shim.so'
    subprocess.run(['gcc', '-shared', '-fPIC', '-o', shim, Path(__file__).with_name('late_shutdown.c'), '-ldl'], check=True)
    with monkeypatch.context() as patch:
        patch.setenv('LD_PRELOAD', str(shim))
        p = start()
    topic = '/cmd_vel/signed' if p.path and 'verifier' in str(p.p.args) else '/cmd_vel/raw'
    listeners = 2 if topic == '/cmd_vel/signed' else 1          # 測試節點自己也訂閱 signed
    need(rig.until(lambda: rig.n.count_subscribers(topic) >= listeners, 20), '節點未就緒')
    rig.spin(1.5)
    p.send(signal.SIGTERM)
    try:
        return p.p.wait(5)
    except subprocess.TimeoutExpired:
        return None


@pytest.mark.parametrize('kind', ['signer', 'verifier'])
def test_idle_node_stops_on_a_single_sigterm(rig, monkeypatch, kind):
    assert stops_on_sigterm(rig, monkeypatch, getattr(rig, kind)) == 0


def test_control_plain_rclpy_node_misses_the_sigterm(rig, monkeypatch):
    """對照：同樣注入下，沒有計時器的 rclpy 節點會卡住，證明注入有效。"""
    assert stops_on_sigterm(rig, monkeypatch, lambda: rig.run([sys.executable, '-c', IDLE_NODE])) is None
