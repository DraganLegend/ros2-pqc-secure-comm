"""Independent adversarial probes v2 against ros2_pqc_fast.evidence.

Covers BOTH audit-line modes:
  - 'leaves' mode (ML-DSA batch over sha256(header+payload) leaves), the common case
  - one-time mode (LM-OTS per command), forced by dropping AUDIT frames
Prints PASS (checker behaved correctly) / FAIL (accepted a forgery) / NOTE.
"""
import json, hashlib, struct, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, '/ws/src/ros2_pqc_fast/test')
import test_channel as T
from ros2_pqc_fast.evidence import check_log, check_line, recover

AUDIT = 6


def make_log(force_one_time):
    root = Path(tempfile.mkdtemp())
    w = T.World(root, relay=True, robot={'audit_log': 'audit.jsonl'}, commander={'audit_period_ms': 40})
    if force_one_time:
        w.relay.filter = lambda f: None if f[0] == AUDIT else f   # drop batch signatures
    robot, commander = T.connected(w)
    sent = []
    limit = time.monotonic() + 8
    while len(sent) < 60 and time.monotonic() < limit:
        p = T.command(float(len(sent)))
        if commander.send(p):
            sent.append(p)
        time.sleep(0.02)
    robot.stat('audited', len(sent))
    time.sleep(0.3)
    robot.close(); commander.close()
    key = (w.commander / 'identity-1.pub').read_bytes()
    wrong = (w.robot / 'identity-1.pub').read_bytes()
    log = (w.robot / 'audit.jsonl').read_text()
    w.relay.close()
    return log, key, wrong


def accepts(text, key):
    try:
        return [p for _, p in check_log(text, key)]
    except ValueError as e:
        return ('REJECT', str(e))


def rechain(entries):
    out, prev = [], '00' * 32
    for e in entries:
        e = dict(e); e['previous'] = prev
        s = json.dumps(e); out.append(s)
        prev = hashlib.sha256(s.encode()).hexdigest()
    return '\n'.join(out)


fails = []
def P(name, ok, detail=''):
    print(f'[{"PASS" if ok else "FAIL"}] {name} {detail}')
    if not ok:
        fails.append(name)


for mode, force in (('leaves', False), ('one_time', True)):
    print(f'\n######## MODE = {mode} ########')
    log, key, wrong = make_log(force)
    lines = log.splitlines()
    entries = [json.loads(l) for l in lines]
    modes = {('one_time' if 'one_time_keys' in e else 'leaves') for e in entries}
    print(f'# {len(lines)} lines, {sum(len(e["records"]) for e in entries)} records, line-modes={modes}')
    want_ot = (mode == 'one_time')
    # choose a line of the desired mode (fallback to any)
    idx = next((i for i, e in enumerate(entries) if ('one_time_keys' in e) == want_ot and e['records']), 0)
    e0 = entries[idx]
    is_ot = 'one_time_keys' in e0
    print(f'# probing line {idx} (one_time={is_ot})')

    base = accepts(log, key)
    P('baseline honest log accepted', base == [bytes.fromhex(r['payload']) for e in entries for r in e['records']] or isinstance(base, list) and len(base) == sum(len(e['records']) for e in entries), f'(n={len(base) if isinstance(base,list) else base})')
    P('wrong signer key rejected', isinstance(accepts(log, wrong), tuple))

    # payload tamper on chosen line
    e = json.loads(json.dumps(e0)); e['records'][0]['payload'] = T.command(777.0).hex()
    r = accepts(rechain(entries[:idx] + [e] + entries[idx+1:]), key)
    P('payload tamper rejected', isinstance(r, tuple), f'-> {r}')

    # signature/leaf tamper on chosen line
    e = json.loads(json.dumps(e0))
    if is_ot:
        s = bytearray(bytes.fromhex(e['records'][0]['one_time_signature'])); s[40] ^= 1
        e['records'][0]['one_time_signature'] = s.hex()
        label = 'one_time_signature flip rejected'
    else:
        s = bytearray(bytes.fromhex(e['leaves'])); s[0] ^= 1; e['leaves'] = s.hex()
        label = 'leaf hash tamper rejected'
    r = accepts(rechain(entries[:idx] + [e] + entries[idx+1:]), key)
    P(label, isinstance(r, tuple), f'-> {r}')

    # LM-OTS forgery (one_time only): modify payload, keep signature, see if recover() still matches committed key
    if is_ot:
        e = json.loads(json.dumps(e0)); rec = e['records'][0]
        transcript = bytes.fromhex(e['transcript'])
        identifier = hashlib.sha256(b'ros2-pqc-fast one-time id\0' + transcript).digest()[:16]
        proofs = bytes.fromhex(e['one_time_keys']); first = e['first']
        hdr = bytes.fromhex(rec['header']); counter, = struct.unpack_from('<Q', hdr, 12)
        committed = proofs[(counter-first)*24:(counter-first+1)*24]
        forged = False
        try:
            cand = recover(e['w'], identifier, counter, hdr + T.command(42.0).encode() if False else hdr + bytes.fromhex(T.command(42.0).hex()), bytes.fromhex(rec['one_time_signature']))
            forged = (cand == committed)
        except Exception:
            forged = False
        P('naive LM-OTS payload forgery fails', not forged, '-> did not match committed key' if not forged else '-> MATCHED!')

    # counter-shift within batch (pick an in-range neighbour to exercise crypto, not just bounds)
    e = json.loads(json.dumps(e0))
    hdr = bytearray(bytes.fromhex(e['records'][0]['header'])); c0, = struct.unpack_from('<Q', hdr, 12)
    size = 24 if is_ot else 32
    batch_n = len(bytes.fromhex(e['one_time_keys' if is_ot else 'leaves'])) // size
    target = c0 + 1 if (c0 - e['first'] + 1) < batch_n else c0 - 1
    struct.pack_into('<Q', hdr, 12, target); e['records'][0]['header'] = hdr.hex()
    r = accepts(rechain(entries[:idx] + [e] + entries[idx+1:]), key)
    P('in-range counter-shift rejected', isinstance(r, tuple), f'-> {r}')

    # tail truncation (completeness, by log holder): drop last line
    r = accepts('\n'.join(lines[:-1]), key)
    print(f'[NOTE] drop last line -> {"ACCEPTED (not detected)" if isinstance(r, list) else r}  (completeness limit, not forgery)')

print('\n=== SUMMARY: forgery FAILs ===', fails if fails else 'NONE')
