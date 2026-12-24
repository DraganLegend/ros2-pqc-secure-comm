"""對真實 verifier_node 送畸形 CDR。隨機突變，沒有 coverage 引導。
用法：live_cdr_fuzz.py SEED CASES [corpus 目錄或反例檔...]。給定檔案時先全部重播，再做隨機突變。"""
import os, random, sys, time
from collections import Counter
import rclpy
from rclpy.serialization import deserialize_message
from ros2_pqc_interfaces.msg import SignedTwist

import cdr, spec, wire
from harness import from_ros
from live import Live

seed, cases = int(sys.argv[1]), int(sys.argv[2])
files = [os.path.join(p, f) for p in sys.argv[3:] if os.path.isdir(p) for f in sorted(os.listdir(p))]
files += [p for p in sys.argv[3:] if os.path.isfile(p)]
corpus = [d for d in (open(f, 'rb').read() for f in files) if len(d) >= 4]  # 更短的封包會卡住測試端自己的 writer
rng, stats, kinds, t0 = random.Random(seed), Counter(), Counter(), time.time()
rclpy.init()
live = Live()
model = spec.RefVerifier(live.keys.trust, live.keys.signed, ready=live.ready, max_ttl=live.max_ttl)
rss0 = live.rss_mib()
for i in range(len(corpus) + cases):
    kind, data = ('corpus', corpus[i]) if i < len(corpus) else wire.mutate(rng, rng.choice(corpus + [wire.TEMPLATE] * 9)
                                                                          if corpus else wire.TEMPLATE)
    original = wire.base(live.keys, time.time_ns(), seq=10 + i)
    raw = wire.apply(data, original)
    raw += bytes(-len(raw) % 4)    # RTPS 會把 payload 補齊到 4 bytes；先補好，測試端與節點才會解碼相同內容
    try:
        try:
            m = from_ros(deserialize_message(raw, SignedTwist))
        except Exception:
            m = None
        events, verified = live.batch([raw, cdr.encode(vars(original))])
        msgs = ([m] if m else []) + [original]
        assert len(events) == len(msgs), f'{len(events)} events，預期 {len(msgs)}'
        want = []
        for x, e in zip(msgs, events):
            allowed = model.step(x, time.time_ns())
            assert e.result_code in allowed, f'{[spec.NAMES[c] for c in allowed]} != {spec.NAMES[e.result_code]}'
            assert (e.source_id, e.key_id) == (spec.shown(x.source), spec.shown(x.key))
            if e.ok:
                want.append(x.cmd)
        assert verified == want
        name = spec.NAMES[events[0].result_code] if m else '無法解碼、無事件(P1-34)'
        if m and events[0].ok:
            known, new = cdr.alias_kinds(cdr.parse(raw), vars(original))
            assert not new, f'新的 wire 別名: {new}'
            stats.update(known or ['OK：受保護欄位與原訊息相同'])
        stats[name] += 1
        kinds[kind] += 1
    except AssertionError as exc:
        path = os.path.join(os.environ.get('ARTIFACTS', '/tmp'), f'live-{seed}-{i}.bin')
        with open(path, 'wb') as fh:
            fh.write(data)
        print(f'FAIL case={i} kind={kind} {exc}\n重播：live_cdr_fuzz.py 0 0 {path}')
        sys.exit(1)
print(f'PASS seed={seed} corpus={len(corpus)} random={cases} seconds={time.time() - t0:.1f} '
      f'RSS={rss0}->{live.rss_mib()} MiB verifier_alive={live.proc.poll() is None}')
print('突變種類:', dict(kinds))
print('突變訊息結果:', dict(stats))
live.stop()
