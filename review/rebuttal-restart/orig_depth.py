"""用原作者的 harness（掛在 /src），只改 publisher 佇列深度。用法：orig_depth.py <深度>"""
import os
import signal
import sys
import time
sys.path.insert(0, '/src/review/restart')
import harness  # noqa: E402

DEPTH = int(sys.argv[1])
_qos = harness.qos
harness.qos = lambda depth=1000, **k: _qos(DEPTH if depth == 1000 else depth, **k)
b = harness.Bench(f'原 harness，depth={DEPTH}')
v = b.verifier()
b.verifier_ready()
out = []
for _ in range(4):
    v.kill(signal.SIGKILL)
    t = time.time()
    v = b.verifier()
    try:
        b.verifier_ready(timeout=8)
        out.append(round(time.time() - t - .3, 2))
    except TimeoutError:
        out.append(None)
print(f'原 harness depth={DEPTH} SIGKILL 後秒數={out}', flush=True)
os._exit(0)
