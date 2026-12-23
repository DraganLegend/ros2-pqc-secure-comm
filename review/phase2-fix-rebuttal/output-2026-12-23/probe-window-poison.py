"""最小重現：c965a7e 在未來時間戳分支消耗了 sequence。驗證是否會讓之後的合法命令被判 REPLAY。"""
import sys; sys.path[:0] = ['/tests/findings']
import rclpy, time
from lib import LocalVerifier, LocalSigner, S as SEC
rclpy.init()
v = LocalVerifier()
sfuture = LocalSigner()
# 1) 合法 signer 的時鐘一度超前 10 分鐘，送出一筆：source_stamp 在未來、sequence = 未來時間（很大）
future = sfuture.sign(1, offset_ns=600 * SEC)
r1 = v.feed(future, offset_ns=0)
# 2) 時鐘校正後（或另一個正常 signer）送出正常命令：sequence = 現在時間 < 剛才那筆
normal = LocalSigner().sign(2)
r2 = v.feed(normal)
print('future-stamped seq =', future.sequence, 'code =', r1.code)
print('later normal  seq =', normal.sequence, 'code =', r2.code)
print('VERDICT:', 'WINDOW POISONED - 合法命令被擋' if r2.code != 'OK' else 'ok - 不受影響')
rclpy.shutdown()
