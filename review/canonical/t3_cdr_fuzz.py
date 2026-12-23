"""T3 以畸形 CDR 直接打真實 verifier_node。記錄 seed、存活、RSS，以及任何被接受的變異。"""
import random, struct, sys
from rclpy.serialization import deserialize_message
from common import *
SEED = int(sys.argv[1]); SECS = float(sys.argv[2]); MODE = sys.argv[3]
R = random.Random(SEED)
rclpy.init()
rig = Rig(log=f'/tmp/t3_{MODE}_{SEED}.log')
seq = 1
print(f'mode={MODE} seed={SEED} seconds={SECS} VmHWM_start={rig.mem()} MiB')


def ping():
    global seq
    seq += 1
    ev, _ = rig.send(cdr(signed_fields(seq=seq)), timeout=5, settle=0)
    got = rig.until(lambda: rig.verified, 1)   # 收完 verified，避免較晚到的訊息被算到下一筆
    return ev is not None and ev.ok and got


if MODE == 'lengths':
    for name in ('frame', 'schema', 'source', 'key', 'digest', 'signature'):
        for n in (0, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF):
            seq += 1
            off = {}
            raw = bytearray(cdr(signed_fields(seq=seq), off))
            raw[off[name]:off[name] + 4] = struct.pack('<I', n)
            ev, tw = rig.send(bytes(raw), timeout=1.0)
            died = not rig.alive()
            rc = rig.proc.returncode
            print(f'{name}.length={n:#x}: {show(ev, tw)} alive={not died} rc={rc} VmHWM={None if died else rig.mem()} MiB')
            if died:
                rig.deaths += 1; rig.start()
    # 零長度封包會讓測試端自己的 writer 停住，另由 t6 / t7 處理
    for name, raw in [('只有 header', b'\0\1\0\0'), ('未知 encapsulation', b'\xff\xff\0\0' + bytes(64)),
                      ('big-endian 標頭配 LE 內容', b'\0\0\0\0' + cdr(signed_fields(seq=10**6))[4:])]:
        try:
            ev, tw = rig.send(raw, timeout=1.0)
            print(f'{name}: {show(ev, tw)} alive={rig.alive()} rc={rig.proc.returncode}')
        except Exception as e:
            print(f'{name}: 測試端 publish 失敗 {type(e).__name__}: {e}')
        if not rig.alive():
            rig.deaths += 1; rig.start()
    print('最後 ping:', ping(), 'deaths=', rig.deaths)
else:
    n = accepted = bad_accept = noevent = ping_fail = 0
    codes = {}
    end = time.monotonic() + SECS
    while time.monotonic() < end:
        seq += 1
        cmd = tuple(R.uniform(-2, 2) for _ in range(6))
        f = signed_fields(cmd, seq=seq)
        off = {}
        f0 = cdr(f, off); raw = bytearray(f0)
        kind = R.choice(['bit', 'bytes', 'trunc', 'len', 'insert', 'small'])
        lim = R.choice([len(raw), 260])   # 一半的變異集中在簽章之前的欄位
        if kind == 'bit':
            raw[R.randrange(4, lim)] ^= 1 << R.randrange(8)
        elif kind == 'bytes':
            for _ in range(R.randint(1, 8)):
                raw[R.randrange(0, lim)] = R.getrandbits(8)
        elif kind == 'trunc':
            raw = raw[:R.randrange(4, lim)]
        elif kind in ('len', 'small'):
            o = off[R.choice(list(off))]
            raw[o:o + 4] = struct.pack('<I', R.getrandbits(32) if kind == 'len' else R.randrange(0, 64))
        else:
            o = R.randrange(4, lim); raw[o:o] = R.randbytes(R.randint(1, 16))
        ev, tw = rig.send(bytes(raw), timeout=0.15, settle=0.002)
        n += 1
        if ev is None:
            noevent += 1
        else:
            codes[CODES[ev.result_code]] = codes.get(CODES[ev.result_code], 0) + 1
        if ev is not None and ev.ok:
            accepted += 1
            tup = lambda t: (t.linear.x, t.linear.y, t.linear.z, t.angular.x, t.angular.y, t.angular.z)
            rig.until(lambda: rig.verified, 1); rig.spin(.05)
            got = [tup(v) for v in rig.verified]
            onwire = tup(deserialize_message(bytes(raw), SignedTwist).command)
            changed = [i for i in range(min(len(raw), len(f0))) if raw[i] != f0[i]]
            print(f'ACCEPT kind={kind} offsets={changed[:8]} len_delta={len(raw) - len(f0)} n_verified={len(got)} same_command={got == [cmd]}')
            if got != [cmd] or onwire != cmd or ev.sequence != seq:
                bad_accept += 1
                print('BAD ACCEPT', kind, 'signed', cmd, 'verified', got, 'wire', onwire, 'seq', seq, ev.sequence, raw.hex())
        if not rig.alive():
            print('DEATH', kind, 'rc=', rig.proc.returncode, bytes(raw)[:300].hex())
            rig.deaths += 1; rig.start()
        elif n % 25 == 0 and not ping():
            ping_fail += 1
    print(f'cases={n} codes={codes} no_event={noevent} accepted={accepted} accepted_with_changed_command={bad_accept} '
          f'ping_fail={ping_fail} deaths={rig.deaths} VmHWM_end={rig.mem()} MiB')
rig.stop()
