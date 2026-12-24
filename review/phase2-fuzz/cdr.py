"""獨立的 SignedTwist CDR 編碼與解析（不使用 rclpy / Fast CDR），用來觀察 wire 上的原始 bytes。"""
import struct

PROTECTED = ('cmd', 'version', 'schema', 'sec', 'nsec', 'seq', 'ttl', 'source', 'key', 'sig_scheme', 'hash_scheme',
             'digest', 'signature')
_LAYOUT = [('hsec', 'i'), ('hnsec', 'I'), ('frame', 's'), ('cmd', '6Q'), ('version', 'B'), ('schema', 's'),
           ('sec', 'i'), ('nsec', 'I'), ('seq', 'Q'), ('ttl', 'I'), ('source', 's'), ('key', 's'),
           ('sig_scheme', 'B'), ('hash_scheme', 'B'), ('digest', 'b'), ('signature', 'b')]


def encode(fields, end='<'):
    """fields 的字串為 str 或 bytes；結尾自動補一個 NUL。end='>' 產生 big-endian CDR。"""
    b = bytearray()
    for name, kind in _LAYOUT:
        v = fields[name]
        if kind in 'sb':
            raw = v.encode() if isinstance(v, str) else v
            raw = raw + b'\0' if kind == 's' else raw
            b.extend(bytes(-len(b) % 4))
            b += struct.pack(end + 'I', len(raw)) + raw
        else:
            size = struct.calcsize(kind[-1])
            b.extend(bytes(-len(b) % size))
            b += struct.pack(end + kind, *(v if name == 'cmd' else (v,)))
    return (b'\0\1\0\0' if end == '<' else bytes(4)) + bytes(b)


def parse(raw, offsets=None):
    """回傳欄位 dict；字串保留 wire 上的完整 bytes（只去掉最後一個 NUL）。
    offsets 收集各欄位在 raw 中的起點（長度欄位的起點），解析失敗時保留已走過的部分。"""
    end = '<' if raw[1] & 1 else '>'
    b, pos, out = raw[4:], 0, {}
    for name, kind in _LAYOUT:
        size = 4 if kind in 'sb' else struct.calcsize(kind[-1])
        pos += -pos % size
        if offsets is not None:
            offsets[name] = pos + 4
        if kind in 'sb':
            n, = struct.unpack_from(end + 'I', b, pos)
            pos += 4
            if pos + n > len(b):
                raise ValueError(name)
            v = bytes(b[pos:pos + n])
            pos += n
            out[name] = v[:-1] if kind == 's' and v.endswith(b'\0') else v
        else:
            v = struct.unpack_from(end + kind, b, pos)
            pos += struct.calcsize(end + kind)
            out[name] = v if name == 'cmd' else v[0]
    return out


def alias_kinds(wire, signed):
    """wire（parse 結果）被接受時，與簽章者送出的 signed 有哪些受保護欄位不同。
    回傳 (已知 P1-32 類別, 無法歸類的欄位)。後者非空就是新發現。"""
    known, new = set(), []
    for name in PROTECTED:
        a, b = wire[name], signed[name]
        b = b.encode() if isinstance(b, str) else b
        if a == b:
            continue
        if name in ('sec', 'nsec') and wire['sec'] * 10**9 + wire['nsec'] == signed['sec'] * 10**9 + signed['nsec']:
            known.add('P1-32:stamp')
        elif name in ('schema', 'source', 'key') and a.split(b'\0')[0] == b:
            known.add('P1-32:nul')
        else:
            new.append(name)
    return known, new
