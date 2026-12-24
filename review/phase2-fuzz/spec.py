"""獨立參考模型。只依文件撰寫，不匯入任何產品模組，也不匯入 rclpy。

依據：
- 編碼：docs/message_spec_zh.md「Canonical Payload」。文件只寫 fixed-width，沒有寫每個整數的寬度；
  sequence 與 ttl_ms 取自 SignedTwist.msg 的型別（uint64、uint32），payload_version 為 uint8，
  source_stamp_ns 文件未定義寬度，這裡取 uint64（現行實作的寬度）。
- 判定：docs/architecture_zh.md「驗證順序」、docs/threat_model_zh.md「TTL / Age」「Replay Protection」。
  修復 P1-03、P1-05、P1-07、P1-22、P1-25、P1-32、P1-34、P1-35 時，文件加了規則，模型同步改嚴（README「修復後的模型改動」）。
"""
from dataclasses import dataclass, replace
import hashlib
import unicodedata

SCHEMA, TOPIC = 'ros2_pqc.twist.v1', '/cmd_vel/raw'
OK, SCHEMA_ERROR, ALG_UNSUPPORTED, DIGEST_MISMATCH, SIG_INVALID, REPLAY, EXPIRED, KEY_NOT_TRUSTED, INTERNAL = range(9)
NAMES = ['OK', 'SCHEMA_ERROR', 'ALG_UNSUPPORTED', 'DIGEST_MISMATCH', 'SIG_INVALID', 'REPLAY', 'EXPIRED',
         'KEY_NOT_TRUSTED', 'INTERNAL_ERROR']
U32, U64 = 2**32 - 1, 2**64 - 1
SKEW_NS = 100 * 10**6   # 文件：未來時間戳與時鐘倒退的容許值


MAX_TTL = 1000          # 文件：max_ttl_ms 的預設值
SHOWN = 256             # 文件：事件中 source_id 與 key_id 的長度上限


def shown(text, limit=SHOWN):
    """事件中的名稱：過長時保留前 limit-1 個字元加 …，控制、格式、未指派與空格以外的空白字元換成 U+FFFD。"""
    if len(text) > limit:
        text = text[:limit - 1] + '…'
    return ''.join(c if c == ' ' or unicodedata.category(c)[0] not in 'CZ' else '\ufffd' for c in text)


def is_finite(bits):
    return bits >> 52 & 0x7ff != 0x7ff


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
    signed(金鑰編號, digest, signature) 查測試端的簽章帳本，不呼叫 liboqs 驗章。
    ready=(最早, 最晚)：verifier 就緒時刻所在的範圍。最早以前簽的一律過期，最晚以後簽的不受影響。"""

    def __init__(self, trust, signed, window=1, topic=TOPIC, ready=(0, 0), max_ttl=MAX_TTL):
        self.trust, self.signed, self.size, self.topic, self.windows = trust, signed, window, topic, {}
        self.ready, self.max_ttl = ready, max_ttl

    def step(self, m, now_ns):
        """回傳允許的 result code 集合；只有文件沒有定義時才會多於一個。"""
        if m.version != 1 or m.schema != SCHEMA:
            return {SCHEMA_ERROR}
        if m.sec < 0 or m.nsec >= 10**9:      # 文件：source_stamp 必須非負且已正規化
            return {SCHEMA_ERROR}
        if not all(map(is_finite, m.cmd)):
            return {SCHEMA_ERROR}
        if m.sig_scheme != 1 or m.hash_scheme != 1:
            return {ALG_UNSUPPORTED}
        enabled, kid = self.trust.get((m.source, m.key), (False, None))
        if not enabled:
            return {KEY_NOT_TRUSTED}
        digest = msg_digest(m, self.topic)
        if digest != m.digest:
            return {DIGEST_MISMATCH}
        if not self.signed(kid, digest, m.signature):
            return {SIG_INVALID}
        window = self.windows.setdefault((m.source, m.key), RefWindow(self.size))
        if now_ns - m.stamp_ns > min(m.ttl, self.max_ttl) * 1_000_000 or m.stamp_ns <= self.ready[0]:
            return {EXPIRED}
        if m.stamp_ns > now_ns + SKEW_NS:
            window.accept(m.seq)      # 文件：序號仍視為用過，時間到了也不能重送
            return {EXPIRED}
        if m.stamp_ns <= self.ready[1]:
            raise ValueError('時間戳落在就緒時刻的不確定範圍，測試不應產生這種訊息')
        return {OK} if window.accept(m.seq) else {REPLAY}


__all__ = [n for n in dir() if not n.startswith('_')] + ['replace']
