"""獨立參考模型。只依文件撰寫，不匯入任何產品模組，也不匯入 rclpy。

依據：
- 編碼：docs/message_spec_zh.md「Canonical Payload」。文件只寫 fixed-width，沒有寫每個整數的寬度；
  sequence 與 ttl_ms 取自 SignedTwist.msg 的型別（uint64、uint32），payload_version 為 uint8，
  source_stamp_ns 文件未定義寬度，這裡取 uint64（現行實作的寬度）。
- 判定：docs/architecture_zh.md「驗證順序」、docs/threat_model_zh.md「TTL / Age」「Replay Protection」。
"""
from dataclasses import dataclass, replace
import hashlib

SCHEMA, TOPIC = 'ros2_pqc.twist.v1', '/cmd_vel/raw'
OK, SCHEMA_ERROR, ALG_UNSUPPORTED, DIGEST_MISMATCH, SIG_INVALID, REPLAY, EXPIRED, KEY_NOT_TRUSTED, INTERNAL = range(9)
NAMES = ['OK', 'SCHEMA_ERROR', 'ALG_UNSUPPORTED', 'DIGEST_MISMATCH', 'SIG_INVALID', 'REPLAY', 'EXPIRED',
         'KEY_NOT_TRUSTED', 'INTERNAL_ERROR']
U32, U64 = 2**32 - 1, 2**64 - 1


@dataclass(frozen=True)
class Msg:
    """SignedTwist 的內容。cmd 是六個 IEEE-754 double 的 64-bit 位元樣式，避免 NaN 比較與轉換問題。"""
    cmd: tuple
    sec: int
    nsec: int
    seq: int
    ttl: int
    source: str
    key: str
    version: int = 1
    schema: str = SCHEMA
    sig_scheme: int = 1
    hash_scheme: int = 1
    digest: bytes = b''
    signature: bytes = b''
    hsec: int = 0
    hnsec: int = 0
    frame: str = ''

    @property
    def stamp_ns(self):
        return self.sec * 10**9 + self.nsec


def encode(*, version, schema, topic, source, key, stamp_ns, seq, ttl, cmd):
    out = bytearray(version.to_bytes(1, 'little'))
    for text in (schema, topic, source, key):
        raw = text.encode('utf-8')
        out += len(raw).to_bytes(4, 'little') + raw
    out += stamp_ns.to_bytes(8, 'little') + seq.to_bytes(8, 'little') + ttl.to_bytes(4, 'little')
    for bits in cmd:
        out += bits.to_bytes(8, 'little')
    return bytes(out)


def decode(raw):
    """encode 的反函數；必須剛好用完所有 bytes。能唯一解碼即代表編碼是單射。"""
    pos = 0

    def take(n):
        nonlocal pos
        if pos + n > len(raw):
            raise ValueError('truncated')
        pos += n
        return raw[pos - n:pos]

    num = lambda n: int.from_bytes(take(n), 'little')
    out = dict(version=num(1))
    for name in ('schema', 'topic', 'source', 'key'):
        out[name] = take(num(4)).decode('utf-8')
    out.update(stamp_ns=num(8), seq=num(8), ttl=num(4), cmd=tuple(num(8) for _ in range(6)))
    if pos != len(raw):
        raise ValueError('trailing bytes')
    return out


def msg_digest(m, topic=TOPIC):
    return hashlib.sha256(encode(version=m.version, schema=m.schema, topic=topic, source=m.source, key=m.key,
                                 stamp_ns=m.stamp_ns, seq=m.seq, ttl=m.ttl, cmd=m.cmd)).digest()


class RefWindow:
    """「重複或過舊 sequence」：保留全部接受過的序號，不做淘汰，因此結構與產品不同。"""

    def __init__(self, size):
        self.size, self.seen = size, []

    def accept(self, seq):
        if seq in self.seen or (self.seen and seq <= max(self.seen) - self.size):
            return False
        self.seen.append(seq)
        return True


class RefVerifier:
    """依文件的 11 步驗證順序。trust: {(source, key): (enabled, 金鑰編號)}；
    signed(金鑰編號, digest, signature) 查測試端的簽章帳本，不呼叫 liboqs 驗章。"""

    def __init__(self, trust, signed, window=64, topic=TOPIC):
        self.trust, self.signed, self.size, self.topic, self.windows = trust, signed, window, topic, {}

    def step(self, m, now_ns):
        """回傳允許的 result code 集合；只有文件沒有定義時才會多於一個。"""
        if m.version != 1 or m.schema != SCHEMA:
            return {SCHEMA_ERROR}
        if m.sig_scheme != 1 or m.hash_scheme != 1:
            return {ALG_UNSUPPORTED}
        enabled, kid = self.trust.get((m.source, m.key), (False, None))
        if not enabled:
            return {KEY_NOT_TRUSTED}
        if m.stamp_ns < 0:   # P1-34：文件沒有規定代碼，只要求拒絕
            return {DIGEST_MISMATCH, INTERNAL, SCHEMA_ERROR}
        digest = msg_digest(m, self.topic)
        if digest != m.digest:
            return {DIGEST_MISMATCH}
        if not self.signed(kid, digest, m.signature):
            return {SIG_INVALID}
        # 文件公式原樣套用：未來時間戳的 age 為負，不算過期。這正是 P1-03，模型不會把它標成錯誤。
        if now_ns - m.stamp_ns > m.ttl * 1_000_000:
            return {EXPIRED}
        window = self.windows.setdefault((m.source, m.key), RefWindow(self.size))
        return {OK} if window.accept(m.seq) else {REPLAY}


__all__ = [n for n in dir() if not n.startswith('_')] + ['replace']
