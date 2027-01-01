"""Stands in for the navigation core that does not exist yet:  fake_core.py SOCKET

Every 0.1 s it says what the last line on stdin set, for example  {"valid": true, "clear": false, "other": false, "late": 0}
(late: seconds to subtract from the time "made"). A line that begins with "raw " is sent once as it is, and "long N" is N bytes.
Prints one line per change: connected, closed, or the last answer of the limiter.
"""
import json, select, socket, sys, time

s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
try:
    s.connect(sys.argv[1])
except OSError as e:
    sys.exit(print(type(e).__name__, flush=True))
print('connected', flush=True)
say, took, due = None, None, 0.0
while True:
    ready = select.select([s, sys.stdin], [], [], max(0.0, due - time.monotonic()))[0]
    try:
        if s in ready:
            answer = s.recv(1000)
            if not answer:
                raise ConnectionError
            if took != (took := json.loads(answer)['took']):
                print(json.dumps({'took': took}), flush=True)
        if sys.stdin in ready:
            line = sys.stdin.readline()
            if not line:
                sys.exit()
            if line.startswith('raw '):
                s.send(line[4:].strip().encode())
            elif line.startswith('long '):
                s.send(b'{' + b' ' * (int(line[5:]) - 1))
            else:
                say, due = json.loads(line), 0.0
        if time.monotonic() >= due:
            due = time.monotonic() + 0.1
            if say:
                s.send(json.dumps({'made': time.monotonic_ns() - int(say.get('late', 0) * 1e9), **{k: say[k] for k in ('valid', 'clear', 'other')}, 'sees': say.get('sees', [])}).encode())
    except OSError:
        sys.exit(print('closed', flush=True))
