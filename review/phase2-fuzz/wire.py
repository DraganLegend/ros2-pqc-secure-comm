"""CDR fuzz 輸入的表示。

輸入是一份「樣板」CDR：時間戳固定，digest 與 signature 全為 0。送出前先找出這些欄位在輸入中的實際位置，
時間戳加上固定差值，digest 與 signature 與真值做 XOR。因此反例與 corpus 不依賴私鑰，
換一把金鑰仍可重播，也不必把任何金鑰提交到 repo。解析不完的輸入只填已找到的欄位。
"""
import os, struct

import cdr
import spec
from spec import Msg

T_STAMP, SEQ = 1_800_000_000 * 10**9, 1000
CMD = tuple(struct.unpack('<6Q', struct.pack('<6d', 0.2, -0.1, 0.3, 0.05, -0.0, 0.15)))
SIG_LEN = 2420


def base(keys, stamp_ns, seq=SEQ, epoch=0):
    source, key, _, kid = keys.identities(epoch)[0]
    m = Msg(cmd=CMD, sec=stamp_ns // 10**9, nsec=stamp_ns % 10**9, seq=seq, ttl=spec.U32, source=source, key=key,
            frame='base')
    m = keys.sign(m, kid)
    assert len(m.signature) == SIG_LEN
    return m


TEMPLATE = cdr.encode(vars(Msg(cmd=CMD, sec=T_STAMP // 10**9, nsec=0, seq=SEQ, ttl=spec.U32, source='A0000', key='k1',
                               frame='base', digest=bytes(32), signature=bytes(SIG_LEN))))
OFF = {}
cdr.parse(TEMPLATE, OFF)


def apply(data, original):
    """樣板空間的輸入 → 以 original 的時間戳、身分、序號、digest、signature 填好的封包。"""
    raw, off = bytearray(data), {}
    if len(raw) < 4:
        return bytes(raw)
    end = '<' if raw[1] & 1 else '>'
    try:
        cdr.parse(data, off)
    except (ValueError, struct.error):
        pass
    for name, delta in (('sec', original.sec - T_STAMP // 10**9), ('nsec', original.nsec), ('seq', original.seq - SEQ)):
        fmt = end + ('Q' if name == 'seq' else 'I')
        at, size = off.get(name), struct.calcsize(fmt)
        if at is not None and at + size <= len(raw):
            struct.pack_into(fmt, raw, at, (struct.unpack_from(fmt, raw, at)[0] + delta) % 256**size)
    at = off.get('source')            # 身分長度固定為 5，只在輸入保留樣板身分時替換
    if at is not None and raw[at + 4:at + 9] == b'A0000':
        raw[at + 4:at + 9] = original.source.encode()
    for name in ('digest', 'signature'):
        at, real = off.get(name), getattr(original, name)
        if at is not None and at + 4 <= len(raw):
            n = min(len(real), struct.unpack_from(end + 'I', raw, at)[0], len(raw) - at - 4)
            if n > 0:
                x = int.from_bytes(raw[at + 4:at + 4 + n], 'big') ^ int.from_bytes(real[:n], 'big')
                raw[at + 4:at + 4 + n] = x.to_bytes(n, 'big')
    return bytes(raw)


def write_seeds(folder):
    """起始 corpus：樣板、完整的 big-endian 編碼、兩種 P1-32 寫法、各長度欄位的極端值、big-endian 標頭。"""
    seeds = {'template': TEMPLATE, 'be_header': b'\0\0' + TEMPLATE[2:], 'trailing': TEMPLATE + b'\0' * 8}
    f = cdr.parse(TEMPLATE)
    seeds['alias_stamp'] = cdr.encode({**f, 'sec': f['sec'] - 1, 'nsec': f['nsec'] + 10**9})
    for name in ('schema', 'source', 'key'):
        seeds['nul_' + name] = cdr.encode({**f, name: f[name] + b'\0x'})
    seeds['big_endian'] = cdr.encode(f, '>')
    for name in ('frame', 'schema', 'source', 'key', 'digest', 'signature'):
        for v in (0, 1, 0xFFFFFFFF):
            b = bytearray(TEMPLATE)
            struct.pack_into('<I', b, OFF[name], v)
            seeds[f'{name}_{v:x}'] = bytes(b)
    for name, raw in seeds.items():
        with open(os.path.join(folder, name), 'wb') as fh:
            fh.write(raw)


def mutate(rng, data=TEMPLATE):
    """隨機突變（沒有 coverage 引導），供真實節點使用；一半集中在簽章之前。回傳 (種類, bytes)。"""
    raw = bytearray(data)
    lim = min(len(raw), rng.choice([len(raw), OFF['signature']]))
    lens = [OFF[n] for n in ('frame', 'schema', 'source', 'key', 'digest', 'signature') if OFF[n] + 4 <= len(raw)]
    kind = rng.choice(['bit', 'bytes', 'truncate', 'length', 'small_length', 'insert', 'delete', 'field'])
    at = rng.randrange(4, lim) if lim > 4 else 4
    if kind == 'bit' and at < len(raw):
        raw[at] ^= 1 << rng.randrange(8)
    elif kind == 'bytes':
        for _ in range(rng.randint(1, 8)):
            raw[rng.randrange(0, lim)] = rng.getrandbits(8)
    elif kind == 'truncate':
        raw = raw[:at]
    elif kind in ('length', 'small_length') and lens:
        struct.pack_into('<I', raw, rng.choice(lens), rng.getrandbits(32) if kind == 'length' else rng.randrange(64))
    elif kind == 'insert':
        raw[at:at] = rng.randbytes(rng.randint(1, 16))
    elif kind == 'delete':
        del raw[at:at + rng.randint(1, 16)]
    elif kind == 'field':          # 保持 CDR 結構合法，只換欄位內容，讓輸入走得更深
        f = cdr.parse(TEMPLATE)
        name = rng.choice(['frame', 'schema', 'source', 'key', 'sec', 'nsec', 'seq', 'ttl', 'version', 'cmd'])
        v = f[name]
        if isinstance(v, bytes):
            v = rng.choice([b'', v + b'\0' + rng.randbytes(4), rng.randbytes(rng.randint(0, 64)), v + b'\xff', v * 2000])
        elif name == 'cmd':
            i = rng.randrange(6)
            v = v[:i] + (rng.choice([0, 1 << 63, 0x7ff8 << 48, rng.getrandbits(64)]),) + v[i + 1:]
        elif name == 'sec':
            v = rng.choice([-2**31, -1, 0, 2**31 - 1, v - 1, v + 1])
        else:
            v = rng.choice([0, 1, v ^ 1, v ^ 128, v + 1 if name in ('nsec', 'seq') else 2])
        raw = bytearray(cdr.encode({**f, name: v}))
    return kind, bytes(raw)
