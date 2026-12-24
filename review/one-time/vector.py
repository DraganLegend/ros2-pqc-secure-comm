#!/usr/bin/env python3
"""依 RFC 8554 第 4 節自行撰寫的 LM-OTS 驗證（n=24），不使用產品程式碼。由 stdin 讀 probe vector 的輸出。"""
import hashlib
import sys
H = lambda *p: hashlib.sha256(b''.join(p)).digest()[:24]
u16, u32 = lambda x: x.to_bytes(2, 'big'), lambda x: x.to_bytes(4, 'big')


def recover(w, I, q, msg, sig):
    p, ls = {2: (101, 6), 4: (51, 4)}[w]
    C, y = sig[:24], [sig[24 * (i + 1):24 * (i + 2)] for i in range(p)]
    Q = H(I, u32(q), u16(0x8181), C, msg)
    coef = lambda s, i: (s[i * w // 8] >> (8 - (w * (i % (8 // w)) + w))) & (2 ** w - 1)
    ck = sum(2 ** w - 1 - coef(Q, i) for i in range(192 // w))
    V, z = Q + u16(ck << ls & 0xffff), []
    for i in range(p):
        t = y[i]
        for j in range(coef(V, i), 2 ** w - 1):
            t = H(I, u32(q), u16(i), bytes([j]), t)
        z.append(t)
    return H(I, u32(q), u16(0x8080), *z)


ok = bad = same = n = 0
for line in sys.stdin:
    w, q, eq, I, pub, sig = line.split()
    w, q, I, pub, sig = int(w), int(q), *map(bytes.fromhex, (I, pub, sig))
    n += 1
    same += eq == '1'
    ok += recover(w, I, q, b'headbody', sig) == pub
    for i in range(len(sig)):
        x = bytearray(sig)
        x[i] ^= 1
        bad += recover(w, I, q, b'headbody', bytes(x)) == pub
    bad += recover(w, I, q, b'headbodz', sig) == pub
    bad += recover(w, I, q ^ 1, b'headbody', sig) == pub
print(f'U0：RFC 8554 獨立驗證 {ok}/{n} 通過；有表與無表簽章相同 {same}/{n}；改動任一 byte 後仍通過 {bad}')
