"""第 3 階段量測前的有效性檢查。只看訊息是否完整、對應是否正確、時鐘能否跨行程比較；不是延遲量測，不輸出延遲。
產品 signer 與 verifier 未修改。由 audit.py validity 執行，每回合使用獨立行程與 ROS_DOMAIN_ID。
"""
import json, signal, subprocess, sys, time

sys.path.insert(0, '/tests')
import rclpy
from lib import Rig, twist

count, rate = int(sys.argv[1]), float(sys.argv[2])
rclpy.init()
rig, out = Rig(), {}
offset = lambda: time.time_ns() - time.monotonic_ns()
off0, offs = offset(), []
s, v = rig.signer(), rig.verifier()

# 就緒：raw 送出後必須走完整條路徑到 verified，連續 20 筆都成功才開始
probe, streak, lost_warm = -1.0, 0, 0
end = time.monotonic() + 60
while streak < 20 and time.monotonic() < end:
    rig.raw.publish(twist(probe))
    ok = rig.until(lambda: rig.got(probe), 0.2)
    streak, lost_warm = (streak + 1, lost_warm) if ok else (0, lost_warm + 1)
    probe -= 1
out.update(ready=streak >= 20, probes_lost_before_ready=lost_warm)
rig.spin(0.3)
rig.signed.clear(), rig.events.clear(), rig.verified.clear()

t0 = time.monotonic()
for i in range(count):
    rig.until(lambda: time.monotonic() >= t0 + i / rate, 5)
    rig.raw.publish(twist(float(i)))
    if i % 50 == 0:
        offs.append(offset() - off0)
rig.until(lambda: len(rig.verified) >= count, 3)
at_verified = len(rig.events)          # verifier 先發 verified 再發 event，最後一筆 event 可能還在路上
rig.until(lambda: len(rig.events) >= count, 3)
want = [float(i) for i in range(count)]
cmd = {m.sequence: m.command.linear.x for m in rig.signed}
out.update(sent=count, signed=len(rig.signed), events_when_last_verified_arrived=at_verified,
           missing_events=[i for i in want if i not in {cmd.get(e.sequence) for e in rig.events}][:5], events=len(rig.events), verified=len(rig.verified),
           signed_in_order=[m.command.linear.x for m in rig.signed] == want,
           verified_in_order=[m.linear.x for m in rig.verified] == want,
           events_map_to_commands=[cmd.get(e.sequence) for e in rig.events] == want,
           not_ok=sum(e.result_code != 0 for e in rig.events),
           publishers_verified=rig.n.count_publishers('/cmd_vel/verified'),
           realtime_minus_monotonic_drift_us=[round(min(offs) / 1e3, 1), round(max(offs) / 1e3, 1)])

# perf_counter 在兩個行程間是否同一時基：子行程的讀值必須落在父行程前後兩次讀值之間
c = subprocess.Popen([sys.executable, '-u', '-c', 'import sys,time\nfor _ in sys.stdin: print(time.perf_counter_ns())'],
                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
bad = 0
for _ in range(500):
    a = time.perf_counter_ns()
    c.stdin.write('\n'); c.stdin.flush()
    b = int(c.stdout.readline())
    bad += not a <= b <= time.perf_counter_ns()
c.stdin.close(); c.wait()
out['perf_counter_out_of_bracket'] = f'{bad}/500'
for p in (s, v):
    p.send(signal.SIGINT)
out['both_exited_after_sigint'] = bool(rig.until(lambda: not s.alive() and not v.alive(), 5))
rig.close()
print(json.dumps(out))
