"""python.cpp 的探針。用法：py_probe.py <接收端設定> <操作端設定>"""
import gc, os, signal, sys, threading, time, resource
from ros2_pqc_fast import _native as n
from ros2_pqc_fast import evidence
T = ('/cmd_vel', 'geometry_msgs/msg/Twist')
bad = 0
def expect(ok, what):
    global bad; bad += not ok; print('通過' if ok else '失敗', what, flush=True)
def raises(kind, f, *a):
    try: f(*a)
    except kind: return True
    except BaseException as e: print('   得到', type(e).__name__, e); return False
    return False
n.generate_keys('/tmp/k.sec', '/tmp/k.pub'); pub = open('/tmp/k.pub', 'rb').read()
for f in (n.verify_one_time_keys, n.verify_audit):
    sizes = [0, 1, 1311, 1312, 1313, 2420, 100000]
    ok = all(f(b'\1' * a, b'\2' * b, b'\3' * c) is False for a in sizes for b in (0, 1, 100000) for c in (0, 1, 2419, 2420, 2421, 100000))
    expect(ok and f(pub, b'm', bytes(2420)) is False, f'{f.__name__}：各種長度都回傳 False')
    expect(all(raises(TypeError, f, *a) for a in ((), (b'',), (b'', b''), ('', b'', b''), (None, None, None), (b'', b'', bytearray(3)), (b'',) * 4)), f'{f.__name__}：型別或個數錯誤丟 TypeError')
r = n.Receiver(*T, sys.argv[1])
stop = False
def pump():
    s = n.Sender(*T, sys.argv[2]); s.wait_ready(5); i = 0
    while not stop: s.send(b'%048d' % i); i += 1; time.sleep(.005)
    s.close()
t = threading.Thread(target=pump); t.start()
got = 0; end = time.time() + 3
while time.time() < end: got += r.receive(.05) is not None
expect(got > 200, f'收到 {got} 筆')
s = r.stats()
expect(set(s) == {'accepted','replayed','expired','forged','unknown_session','handshakes','handshakes_refused','audited','one_time_only','unsigned'} and s['accepted'] == got, f'stats 欄位與數值 {s}')
# 參考計數與記憶體
def rss(): gc.collect(); return int(open('/proc/self/statm').read().split()[1]) * 4
key, msg, sig = bytes(1312), b'x' * 50000, bytes(2420)
for _ in range(2000): r.stats(); n.verify_one_time_keys(key, msg, sig)
a = rss(); before = [sys.getrefcount(x) for x in (key, msg, sig, None)]
for _ in range(200000): r.stats()
for _ in range(20000): n.verify_one_time_keys(key, msg, sig)
after = [sys.getrefcount(x) for x in (key, msg, sig, None)]
expect(rss() - a < 2000 and before[:3] == after[:3] and abs(before[3] - after[3]) < 50, f'22 萬次呼叫：RSS 增加 {rss() - a} KiB，參考計數 {before} → {after}')
# decode：例外、演練次數、參考
calls = [0]
def decode(p): calls[0] += 1; return bytes(p)
end = time.time() + 2; got = 0; base = sys.getrefcount(decode)
while time.time() < end: got += r.receive(.05, decode) is not None
expect(calls[0] > got and sys.getrefcount(decode) == base, f'decode 演練 {calls[0] - got} 次、收到 {got} 筆，參考計數不變')
def broken(p): raise ValueError('decode 失敗')
errors = 0; end = time.time() + 1
while time.time() < end:
    try: r.receive(.05, broken)
    except ValueError: errors += 1
expect(errors > 50, f'decode 例外傳到呼叫端 {errors} 次，沒有當機')
# 演練中按 Ctrl-C：訊號處理會在 decode 內執行，例外不能被吃掉
def slow(p):
    x = 0
    for i in range(300): x += i
    return x
lost = seen = 0
def loop():
    end = time.time() + .15
    while time.time() < end: r.receive(.05, slow)
for i in range(60):
    try:
        threading.Timer(.03 + .001 * (i % 20), os.kill, (os.getpid(), signal.SIGINT)).start()
        loop(); lost += 1
    except KeyboardInterrupt: seen += 1
print(f'結果 Ctrl-C 60 次（有 decode）：傳到呼叫端 {seen}、被吃掉 {lost}', flush=True)
lost = seen = 0
for i in range(60):
    try:
        threading.Timer(.03 + .001 * (i % 20), os.kill, (os.getpid(), signal.SIGINT)).start()
        end = time.time() + .15
        while time.time() < end: r.receive(.05)
        lost += 1
    except KeyboardInterrupt: seen += 1
print(f'結果 Ctrl-C 60 次（沒有 decode）：傳到呼叫端 {seen}、被吃掉 {lost}', flush=True)
# 逾時的極端值
for v in (float('inf'), float('nan'), 1e30, 3e6, -1.0):
    q = time.time(); c = 0
    try:
        while time.time() - q < .2: r.receive(v); c += 1
    except ValueError as e: print(f'結果 receive({v})：ValueError {e}', flush=True); continue
    print(f'結果 receive({v})：0.2 秒內返回 {c} 次', flush=True)
# 另一執行緒在 receive 途中 close
def closer(): time.sleep(.3); r.close()
threading.Thread(target=closer).start()
expect(raises(RuntimeError, lambda: [r.receive(.05, decode) for _ in range(1000000)]), '接收途中 close：之後丟 RuntimeError，沒有當機')
expect(raises(RuntimeError, r.stats), 'close 後 stats() 丟 RuntimeError')
stop = True; t.join(); print('失敗', bad, '項')
