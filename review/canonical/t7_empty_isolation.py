"""T7 零長度封包的影響範圍：攻擊者與合法 publisher 都事先連上，合法訊息是否受影響。"""
import sys
from common import *
rclpy.init()
W, K = int(sys.argv[1]), int(sys.argv[2])   # 攻擊 writer 數、每個 writer 的零長度封包數
rig = Rig(log=f'/tmp/t7_{W}_{K}.log')
q = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
atk = [rig.create_publisher(SignedTwist, '/cmd_vel/signed', q) for _ in range(W)]
rig.until(lambda: all(a.get_subscription_count() == 1 for a in atk), 10); rig.spin(1)
s = 0


def legit(n):
    global s
    r = []
    for _ in range(n):
        s += 1
        e, tw = rig.send(cdr(signed_fields(seq=s)), timeout=2)
        r.append(CODES[e.result_code] if e and e.sequence == s and tw else 'NO EVENT')
    return {c: r.count(c) for c in set(r)}


print(f'writers={W} empties={K} 攻擊前 合法: {legit(5)}')
for _ in range(K):
    for a in atk:
        a.publish(b'')
rig.spin(1)
print(f'writers={W} empties={K} 攻擊後 合法: {legit(30)} alive={rig.alive()}')
rig.stop()
