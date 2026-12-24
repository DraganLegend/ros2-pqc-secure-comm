import json, socket, threading, time, tempfile
from pathlib import Path
from ros2_pqc_tool.authority import Authority
from ros2_pqc_tool import pairing

root = Path(tempfile.mkdtemp())
auth = Authority.create(root, 'fleet', 0, 365)
# admit two members so the roster is non-trivial (simulate a robot and an operator)
import ros2_pqc_tool.host as H
for who, op, cmds, addr in (('robot1', False, ['/robot1/cmd_vel'], '10.8.0.2'), ('station', True, [], '10.8.0.9')):
    h = H.Host.create(Path(tempfile.mkdtemp()), who, op, cmds, addr, 'classical', [])
    auth.admit(h.request(), op)
auth.publish()

# Start serve WITHOUT a code (the 'serve' command used for renewals/updates).
t = threading.Thread(target=pairing.serve, kwargs=dict(authority=auth, listen='127.0.0.1', port=47991, changed=lambda b: None), daemon=True)
t.start(); time.sleep(0.5)

# An outsider with NO code connects and asks for the bundle.
with socket.create_connection(('127.0.0.1', 47991), timeout=5) as c:
    c.sendall(json.dumps({'op': 'bundle'}).encode()); c.shutdown(socket.SHUT_WR)
    data = b''
    while True:
        chunk = c.recv(65536)
        if not chunk: break
        data += chunk
ans = json.loads(data)
if 'bundle' in ans:
    from ros2_pqc_tool.common import unseal
    body, keys = unseal('bundle', ans['bundle'])
    print('UNAUTHENTICATED op=bundle SUCCEEDED, no code given.')
    print('fleet:', body['fleet'], 'version:', body['version'], 'domain:', body['domain'])
    for name, m in body['members'].items():
        print(f'  member={name} operator={m["operator"]} address={m["address"]} commands={m["commands"]}')
else:
    print('no bundle in answer:', ans)
