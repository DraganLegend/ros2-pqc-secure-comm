"""Coverage 引導的 fuzzing（Atheris / libFuzzer）。用法：
  python3 fuzz_atheris.py {canonical|sequence|cdr} [libFuzzer 參數] [corpus 目錄]
只有產品 Python 模組加了 coverage instrumentation；liboqs、rclpy 與 Fast CDR 的 C/C++ 程式碼沒有，
所以引導訊號不包含 CDR 解碼器與密碼函式庫內部。
canonical 編碼幾乎沒有分支，沒有可用的引導訊號，因此 canonical 模式改用自訂 mutator 產生隨機輸入，實質上是隨機 fuzzing。
cdr 模式有一半突變來自 wire.mutate（認得 CDR 結構），另一半是 libFuzzer 內建突變。
"""
import json, os, random, sys
from collections import Counter
import atheris
import rclpy.node, rclpy.time, geometry_msgs.msg, ros2_pqc_interfaces.msg  # noqa: 先載入，不加 instrumentation
import yaml, oqs  # noqa
with atheris.instrument_imports(include=['ros2_pqc_crypto', 'ros2_pqc_verifier']):
    import ros2_pqc_crypto.adapters.twist_adapter, ros2_pqc_crypto.key_store  # noqa
    import ros2_pqc_crypto.replay_window, ros2_pqc_verifier.verifier_node  # noqa

import spec
from ops import MUTATIONS, Op, run_sequence
from spec import U32, U64

MODE = sys.argv.pop(1)
STATS, RUNS = Counter(), 0
OUT = os.environ.get('FUZZ_STATS')


def count():
    global RUNS
    RUNS += 1
    if OUT and RUNS % 100 == 0:
        with open(OUT, 'w') as fh:
            json.dump(dict(mode=MODE, argv=sys.argv[1:], execs=RUNS, **STATS), fh, ensure_ascii=False)


def random_mutator(data, max_size, seed):
    rng = random.Random(seed)
    return rng.randbytes(rng.randint(60, min(max_size, 600)))


def cdr_mutator(data, max_size, seed):
    import wire
    rng = random.Random(seed)
    if rng.random() < 0.5 or len(data) < 8:
        return atheris.Mutate(data, max_size)
    return wire.mutate(rng, data)[1][:max_size]


def f64(p):
    from strategies import SPECIAL
    return p.PickValueInList(SPECIAL) if p.ConsumeBool() else p.ConsumeUInt(8)


def finite(p):
    b = f64(p)
    return b if spec.is_finite(b) else b ^ 1 << 62


def canonical_target():
    from geometry_msgs.msg import Twist
    from harness import fill_twist
    from ros2_pqc_crypto.adapters import TwistAdapter

    def one(data):
        p = atheris.FuzzedDataProvider(data)
        text = lambda: p.ConsumeUnicodeNoSurrogates(p.ConsumeIntInRange(0, 40))
        f = dict(version=p.ConsumeUInt(1), schema=text(), topic=text(), source=text(), key=text(),
                 stamp_ns=p.ConsumeUInt(8), seq=p.ConsumeUInt(8), ttl=p.ConsumeUInt(4), cmd=tuple(f64(p) for _ in range(6)))
        got = TwistAdapter(payload_schema=f['schema'], payload_version=f['version']).build_canonical_bytes(
            fill_twist(Twist(), f['cmd']), topic_name=f['topic'], source_id=f['source'], key_id=f['key'],
            source_stamp_ns=f['stamp_ns'], sequence=f['seq'], ttl_ms=f['ttl'])
        assert got == spec.encode(**f)
        assert spec.decode(got) == f
        count()
    return one


def sequence_target():
    from harness import Bench
    bench, ms = Bench(), 10**6

    def one(data):
        p = atheris.FuzzedDataProvider(data)
        window = p.PickValueInList([1, 2, 3, 64])
        base = p.PickValueInList([0, 1000, 2**63 - 5, U64 - 140])
        seq = []
        while p.remaining_bytes() and len(seq) < 10:
            seq.append(Op(
                resend=p.ConsumeIntInRange(0, 9) if p.ConsumeUInt(1) < 48 else -1, who=p.ConsumeIntInRange(0, 9) % 5,
                seq=base + p.ConsumeIntInRange(0, 140), mutation=p.PickValueInList(list(MUTATIONS) + ['none'] * 8),
                arg=p.ConsumeUInt(8), ttl=p.PickValueInList([0, 1, 500, 500, 500, U32]),
                age=p.PickValueInList([0, 0, 0, 1, -1, ms, ms + 1, 500 * ms, 500 * ms + 1, -spec.SKEW_NS, -spec.SKEW_NS - 1, -3000 * ms]),
                advance=p.PickValueInList([0, 0, ms, 300 * ms]), cmd=(finite(p), finite(p), 0, 0, 0, f64(p))))
        run_sequence(bench, seq, window, STATS)
        STATS['messages'] += len(seq)
        count()
    return one


def cdr_target():
    from rclpy.serialization import deserialize_message
    from ros2_pqc_interfaces.msg import SignedTwist
    from harness import Bench, check, from_ros, to_ros
    import cdr
    import wire
    bench = Bench()
    now = wire.T_STAMP + 5
    original = wire.base(bench.keys, now)
    follow = wire.base(bench.keys, now, seq=wire.SEQ + 1)

    def one(data):
        raw = wire.apply(data, original)
        count()
        if len(raw) < 4:
            return
        try:
            m = from_ros(deserialize_message(raw, SignedTwist))
        except Exception:
            STATS['無法解碼'] += 1
            return
        model = bench.reset()
        event, verified = bench.feed(to_ros(m), now)
        check(m, model.step(m, now), event, verified, now)
        STATS[spec.NAMES[event.result_code]] += 1
        if event.ok:
            known, new = cdr.alias_kinds(cdr.parse(raw), vars(original))
            assert not new, f'新的 wire 別名: {new}'
            STATS.update(known or ['OK：受保護欄位與原訊息相同'])
        # 畸形訊息被拒後，原訊息與下一筆合法訊息都必須照常處理
        assert bench.feed(to_ros(original), now)[0].ok == (not event.ok)
        assert bench.feed(to_ros(follow), now)[0].ok
    return one


if __name__ == '__main__':
    target = dict(canonical=canonical_target, sequence=sequence_target, cdr=cdr_target)[MODE]()
    if MODE == 'cdr':
        import wire
        for d in [a for a in sys.argv[1:] if not a.startswith('-') and os.path.isdir(a)][:1]:
            wire.write_seeds(d)
    mutator = dict(canonical=random_mutator, cdr=cdr_mutator).get(MODE)
    atheris.Setup(sys.argv, target, **(dict(custom_mutator=mutator) if mutator else {}))
    atheris.Fuzz()
