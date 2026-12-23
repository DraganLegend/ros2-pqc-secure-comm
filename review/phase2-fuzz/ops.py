"""訊息序列的共同表示。Hypothesis 與 Atheris 都產生 Op，之後走同一段建構與檢查程式。"""
from collections import Counter
from dataclasses import dataclass

import spec
from harness import check, to_ros
from spec import U32, U64, Msg, replace

T0 = 1_800_000_000 * 10**9
MUTATIONS = ('none', 'cmd', 'seq', 'ttl', 'sec', 'nsec', 'source', 'key', 'version', 'schema', 'sig_scheme',
             'hash_scheme', 'digest_bit', 'digest_len', 'sig_bit', 'sig_len', 'wrong_signer', 'wrong_topic', 'swap_sig')


@dataclass(frozen=True)
class Op:
    who: int = 0            # Keys.identities 的索引
    seq: int = 0
    cmd: tuple = (0,) * 6
    ttl: int = 500
    age: int = 0            # ns；負值為未來時間戳
    advance: int = 0        # 這筆之前時鐘前進的 ns
    mutation: str = 'none'
    arg: int = 1            # 突變的參數，任意非負整數
    resend: int = -1        # >=0：改為原封不動重送先前第 resend 筆


def _flip(raw, arg):
    b = bytearray(raw)
    i = arg % (len(b) * 8)
    b[i // 8] ^= 1 << (i % 8)
    return bytes(b)


def _cut(raw, arg):
    """長度改變：刪尾或加尾。"""
    n = arg % (len(raw) + 40)
    return raw[:n] if n < len(raw) else raw + bytes(n - len(raw) + 1)


def mutate(m, op, idents, prev):
    """簽章後只改一個受保護欄位。回傳值必定與 m 不同（swap_sig 沒有前一筆時除外）。"""
    k, a = op.mutation, op.arg
    if k == 'cmd':
        i, delta = a % 6, a // 6 % U64 + 1
        return replace(m, cmd=m.cmd[:i] + ((m.cmd[i] + delta) & U64,) + m.cmd[i + 1:])
    if k == 'seq':
        return replace(m, seq=(m.seq + a % U64 + 1) & U64)
    if k == 'ttl':
        return replace(m, ttl=(m.ttl + a % U32 + 1) & U32)
    if k == 'sec':
        return replace(m, sec=(m.sec + 2**31 + a % U32 + 1) % 2**32 - 2**31)
    if k == 'nsec':
        return replace(m, nsec=(m.nsec + a % U32 + 1) & U32)
    if k in ('source', 'key'):       # 優先換成另一個受信任、且可能同一把公鑰的身分
        cur = getattr(m, k)
        pool = [s for s in [i[k == 'key'] for i in idents] + ['', cur + 'x', cur + '\0', cur[:-1]] if s != cur]
        return replace(m, **{k: pool[a % len(pool)]})
    if k in ('version', 'sig_scheme', 'hash_scheme'):
        return replace(m, **{k: (getattr(m, k) + a % 255 + 1) & 255})
    if k == 'schema':
        return replace(m, schema=['', 'ros2_pqc.twist.v2', m.schema + ' ', m.schema + '\0', m.schema.upper()][a % 5])
    if k == 'digest_bit':
        return replace(m, digest=_flip(m.digest, a))
    if k == 'digest_len':
        return replace(m, digest=_cut(m.digest, a))
    if k == 'sig_bit':
        return replace(m, signature=_flip(m.signature, a))
    if k == 'sig_len':
        return replace(m, signature=_cut(m.signature, a))
    if k == 'swap_sig' and prev is not None and prev.digest != m.digest:
        return replace(m, signature=prev.signature)
    return m


def build(op, keys, now_ns, history, idents=None):
    """依 Op 產生訊息，並記入 history。wrong_signer / wrong_topic 是由持有其他合法金鑰或 topic 的人簽的。"""
    if 0 <= op.resend < len(history):
        m = history[op.resend]
    else:
        idents = idents or keys.identities()
        source, key, _, kid = idents[op.who % len(idents)]
        stamp = max(0, now_ns - op.age)
        m = Msg(cmd=op.cmd, sec=stamp // 10**9, nsec=stamp % 10**9, seq=op.seq, ttl=op.ttl, source=source, key=key)
        m = keys.sign(m, 1 - kid if op.mutation == 'wrong_signer' else kid,
                      '/other' if op.mutation == 'wrong_topic' else spec.TOPIC)
        m = mutate(m, op, idents, history[-1] if history else None)
    history.append(m)
    return m


def run_sequence(bench, ops, window=1, stats=None):
    """逐筆與參考模型比對；再移除被拒訊息重跑，確認被拒訊息沒有影響其他訊息的結果。
    例外是領先超過容許值的合法簽章：它會用掉序號，因此保留在重跑中。"""
    model, now, history, trace = bench.reset(window), T0, [], []
    for op in ops:
        now += op.advance
        m = build(op, bench.keys, now, history)
        event, verified = bench.feed(to_ros(m), now)
        check(m, model.step(m, now), event, verified, now)
        trace.append((m, now, event.result_code))
        if stats is not None:
            stats[spec.NAMES[event.result_code]] += 1
            if event.ok and now < m.stamp_ns:
                stats['OK 且為 100 ms 內的未來時間戳'] += 1
    # 蛻變性質：不依賴參考模型
    ahead = lambda t: t[2] == spec.EXPIRED and t[0].stamp_ns > t[1] + spec.SKEW_NS
    kept = [t for t in trace if t[2] == spec.OK or ahead(t)]
    if len(kept) < len(trace):
        bench.reset(window)
        for m, at, code in kept:
            assert bench.feed(to_ros(m), at)[0].result_code == code, '移除被拒訊息後，原本接受的訊息變成拒絕'
    return trace


def new_stats():
    return Counter()
