"""395b2d2 的 wait_in_pieces。argv: 接收端設定 操作端設定"""
import random, signal, os, sys, threading, time
from ros2_pqc_fast import _native as n
T = ('/cmd_vel', 'geometry_msgs/msg/Twist')
r = n.Receiver(*T, sys.argv[1]); s = n.Sender(*T, sys.argv[2])
warm = threading.Thread(target=lambda: s.wait_ready(5)); warm.start(); warm.join()
decode = lambda p: int(p)
class Halt(Exception): pass
armed = False
def once(*_):  # 處理前一次時不再丟出，避免打斷測試架本身
    global armed
    if armed: armed = False; raise KeyboardInterrupt
signal.signal(signal.SIGINT, once)
# 1. 不規則間隔，跨越 100 ms 分段；途中另有 Python 執行緒占用 GIL，並反覆 Ctrl-C
for title, ints, hook in (('不中斷、無 decode', 0, None), ('不中斷、有 decode', 0, decode), ('每 50 ms 一次 Ctrl-C、無 decode', 1, None), ('每 50 ms 一次 Ctrl-C、有 decode', 1, decode)):
    sent = []; done = threading.Event()
    def pump():
        rnd = random.Random(1)
        for i in range(120):
            time.sleep(rnd.choice((.001, .02, .0999, .1, .1001, .15)))
            if s.send(b'%d' % i): sent.append(i)
        time.sleep(.3); done.set()
    def spin():
        while not done.is_set(): sum(range(2000))
    def kill():
        while not done.is_set(): time.sleep(.05); done.is_set() or os.kill(os.getpid(), signal.SIGINT)
    before = r.stats()['accepted']; ts = [threading.Thread(target=f) for f in ((pump, spin, kill) if ints else (pump, spin))]
    got = []; stops = 0
    while True:
        try:
            if not ts[0].ident: [t.start() for t in ts]
            armed = bool(ints)
            while not done.is_set():
                x = r.receive(1.0, hook) if hook else r.receive(1.0)
                if x: got.append(int(x[0]))
            armed = False; break
        except KeyboardInterrupt: stops += 1
    armed = False; [t.join() for t in ts]
    print(f'{title}：送出 {len(sent)}、receiver 交出 {r.stats()["accepted"] - before}、呼叫端拿到 {len(got)}（中斷時剛交出的那筆會隨例外遺失）（順序正確 {got == sorted(set(got))}）、中斷 {stops} 次', flush=True)
# 2. 訊號處理丟出 Exception 的子類別
def alarm(*_): raise Halt()
signal.signal(signal.SIGUSR1, alarm)
stop = threading.Event()
def steady():
    while not stop.is_set(): s.send(b'1'); time.sleep(.01)
t = threading.Thread(target=steady); t.start(); time.sleep(.3)
for name, hook in (('無 decode', None), ('有 decode', decode)):
    seen = 0
    for i in range(60):
        threading.Timer(.03 + .001 * (i % 20), os.kill, (os.getpid(), signal.SIGUSR1)).start()
        end = time.time() + .15
        try:
            while time.time() < end: r.receive(.05, hook)
        except Halt: seen += 1
    print(f'訊號處理丟出 Exception 子類別、{name}：60 次中傳到呼叫端 {seen}', flush=True)
stop.set(); t.join()
# 3. 長時間 receive 途中由另一執行緒 close
q = time.time(); w = threading.Thread(target=lambda: r.receive(3)); w.start(); time.sleep(.3); r.close(); w.join()
print(f'receive(3) 途中 close：接收執行緒 {time.time() - q:.1f} 秒後才結束', flush=True)
