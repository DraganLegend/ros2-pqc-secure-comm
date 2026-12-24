#!/usr/bin/env python3
"""SROS2 開關比較的共用部分，以及「防護是否真的生效」的檢查。

A＝不啟用，B＝啟用（Enforce）。兩版用同一份安裝、同一組金鑰、同樣的 --enclave 參數，只差三個 ROS_SECURITY_* 環境變數。

  sros2_ab.py keystore <工作區>      建立暫時 keystore（只在容器內，不寫入結果目錄）
  sros2_ab.py check <輸出檔>         生效檢查，任何一項不符就以非 0 結束

生效檢查：每種設定各跑一次完整路徑，同時有一個沒有憑證的行程在同一個 domain 竊聽並發佈假命令。
A 必須攻擊成功、而且共享記憶體裡找得到明文，否則 B 的「被擋下」沒有意義。
"""
import glob
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEYSTORE = '/sros2-keystore'
SECURE = {'ROS_SECURITY_KEYSTORE': KEYSTORE, 'ROS_SECURITY_ENABLE': 'true', 'ROS_SECURITY_STRATEGY': 'Enforce'}
ENCLAVE = {'signer': '/ros2_pqc/signer', 'verifier': '/ros2_pqc/verifier', 'runner': '/ros2_pqc/bench'}
PLAINTEXT = b'ros2_pqc.twist.v1'  # signed 訊息的 payload_schema，只出現在使用者資料中
FAKE = 50  # 假命令的 linear.x；runner 會把它算成重複，或提早出現的第 50 筆


def configure(matrix):
    """讓 run_matrix.launch 依名稱開頭的 A／B 決定是否啟用 SROS2。"""
    if any(k in os.environ for k in SECURE):
        raise SystemExit('外層環境已有 ROS_SECURITY_*，A 版不會是乾淨的關閉狀態')
    matrix.ENCLAVE = ENCLAVE
    matrix.SECURE = {'B': SECURE}


def assert_loaded(name, log):
    """每次啟動都查：B 的三個行程都要從自己的 enclave 載入憑證，A 一個都不能。"""
    found = sorted(p for p in ENCLAVE.values() if f'Found security directory: {KEYSTORE}/enclaves{p}' in log)
    expected = sorted(ENCLAVE.values()) if name.startswith('B') else []
    if found != expected:
        raise RuntimeError(f'{name}: SROS2 狀態不符，載入憑證的 enclave 為 {found}\n{log[-2000:]}')


def keystore(workspace):
    def security(*args):
        subprocess.run(['ros2', 'security', *map(str, args)], check=True, capture_output=True)
    product = Path(workspace) / 'src/ros2_pqc_bringup/security/policy.xml'
    security('create_keystore', KEYSTORE)
    for role, path in ENCLAVE.items():
        security('create_enclave', KEYSTORE, path)
        security('create_permission', KEYSTORE, path, HERE / 'sros2_bench_policy.xml' if role == 'runner' else product)
    # 產生工具把建立當下的 ROS_DOMAIN_ID 寫死在 governance 與 permissions。量測每次啟動都換 domain（1 到 100），
    # 所以只把 domain 改成範圍，再用同一個 CA 重新簽章；其他規則不變。
    from sros2 import _utilities
    root = Path(KEYSTORE)
    for xml in [x for x in root.glob('enclaves/**/*.xml') if not x.is_symlink()]:
        text, changed = re.subn(r'<id>\d+</id>', '<id_range><min>1</min><max>100</max></id_range>', xml.read_text())
        if not changed:
            raise SystemExit(f'{xml} 沒有 domain 欄位')
        xml.write_text(text)
        _utilities.create_smime_signed_file(root / 'public/permissions_ca.cert.pem', root / 'private/permissions_ca.key.pem', xml, xml.with_suffix('.p7s'))


def outsider(seconds):
    """沒有憑證的節點：訂閱三個 topic，並持續發佈假的 raw 與 verified。"""
    import rclpy
    from geometry_msgs.msg import Twist
    from ros2_pqc_interfaces.msg import SignedTwist
    rclpy.init(args=[])
    node = rclpy.create_node('outsider')
    seen = {'raw': 0, 'signed': 0, 'verified': 0}

    def count(key):
        def on_message(msg):
            if getattr(msg, 'command', msg).angular.z == 0.1:  # 只算 runner 的合法命令，不算自己的假命令
                seen[key] += 1
        return on_message
    for key, kind in (('raw', Twist), ('signed', SignedTwist), ('verified', Twist)):
        node.create_subscription(kind, f'/cmd_vel/{key}', count(key), 10)
    publishers = [node.create_publisher(Twist, f'/cmd_vel/{key}', 10) for key in ('raw', 'verified')]
    fake = Twist()
    fake.linear.x, fake.angular.z = float(FAKE), 0.5
    end, sent = time.monotonic() + seconds, 0
    while time.monotonic() < end:
        for publisher in publishers:
            publisher.publish(fake)
        sent += 1
        rclpy.spin_once(node, timeout_sec=0.02)
    print(json.dumps({'sent': sent, **seen}), flush=True)
    os._exit(0)


def check(target):
    import run_matrix as m
    configure(m)
    m.WS.update(A='/ws_A', B='/ws_A')
    m.KEYS = '/keys_A'
    report, failed = {}, []
    for version in 'AB':
        name = f'{version}_check'
        m.OVERHEAD[name] = (version, False)
        env = {**m.base_env(version), 'ROS_DOMAIN_ID': str(m.state['domain'] % 100 + 1)}  # launch 下一個會用的 domain
        rogue = subprocess.Popen([sys.executable, __file__, 'outsider', '12'], env=env, stdout=subprocess.PIPE, text=True)
        plaintext, stop = [False], threading.Event()

        def scan():
            while not stop.wait(0.2):
                for path in glob.glob('/dev/shm/fastrtps_*'):
                    try:
                        plaintext[0] |= PLAINTEXT in Path(path).read_bytes()
                    except OSError:
                        pass
        thread = threading.Thread(target=scan)
        thread.start()
        try:
            data = m.launch(name, m.new_dir(), warm=100, count=500, start='matched')
        finally:
            stop.set()
            thread.join()
        heard = json.loads(rogue.communicate(timeout=30)[0].splitlines()[-1])
        report[version] = {'外人收到的合法命令': {k: heard[k] for k in ('raw', 'signed', 'verified')}, '外人發佈次數': heard['sent'],
                           '下游收到的重複或假命令': int(data['runner_duplicates'].sum()), '合法命令遺失': int((data['runner_verified'] == 0).sum()),
                           '共享記憶體中有明文': plaintext[0]}
        got = [*report[version]['外人收到的合法命令'].values(), report[version]['下游收到的重複或假命令'], int(plaintext[0])]
        if (version == 'A' and not all(got)) or (version == 'B' and (any(got) or report[version]['合法命令遺失'])):
            failed.append(version)
    governance = (Path(KEYSTORE) / 'enclaves/governance.xml').read_text()
    report['governance'] = sorted({line.strip() for line in governance.splitlines() if 'protection' in line or 'unauthenticated' in line or 'access_control' in line})
    report['結果'] = f'不符：{failed}' if failed else '通過'
    text = json.dumps(report, ensure_ascii=False, indent=1)
    Path(target).write_text(text + '\n')
    print(text, flush=True)
    raise SystemExit(bool(failed))


if __name__ == '__main__':
    {'keystore': keystore, 'check': check, 'outsider': lambda s: outsider(float(s))}[sys.argv[1]](sys.argv[2])
