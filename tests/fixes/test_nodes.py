"""修正時採用的規則，以產品執行檔驗證。與 test_rules.py 分開，避免行程內節點留在同一個 domain。"""
from geometry_msgs.msg import Twist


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
