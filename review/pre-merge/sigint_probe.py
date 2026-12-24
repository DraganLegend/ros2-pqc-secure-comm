"""對範例接收程式每 0.25 秒送一次 SIGINT，記錄第幾次才停。argv: 接收端設定 操作端設定"""
import os, signal, subprocess, sys, threading, time
from ros2_pqc_fast import _native as n
for mode in ('none', 'rclpy'):
    for hz in (0, 10, 100):
        results = []
        for _ in range(3):
            p = subprocess.Popen([sys.executable, os.path.dirname(__file__) + '/sigint_receiver.py', sys.argv[1], mode], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            p.stdout.readline(); s = n.Sender('/cmd_vel', 'geometry_msgs/msg/Twist', sys.argv[2]); s.wait_ready(5); stop = threading.Event()
            def pump():
                while not stop.is_set():
                    if hz: s.send(bytes(48))
                    time.sleep(1 / hz if hz else .1)
            t = threading.Thread(target=pump); t.start(); time.sleep(2)
            for k in range(1, 9):
                p.send_signal(signal.SIGINT)
                try: p.wait(.25); break
                except subprocess.TimeoutExpired: pass
            results.append(str(k) if p.poll() is not None else '8 次後仍在執行')
            if p.poll() is None: p.kill(); p.wait()
            stop.set(); t.join(); s.close()
        print(f'{mode}、命令 {hz} Hz：第幾次 SIGINT 才停：{results}', flush=True)
