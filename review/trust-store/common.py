"""共用工具。所有金鑰都在執行時產生，只寫入容器的暫存目錄。"""
import hashlib
import sys
from pathlib import Path

import oqs
import yaml

from ros2_pqc_crypto.adapters import TwistAdapter

ALG = 'ML-DSA-44'
SRC, KID, TOPIC = 'demo_source', 'demo_mldsa44_key_1', '/cmd_vel/raw'
PK_LEN, SK_LEN = 1312, 2560


def keypair():
    with oqs.Signature(ALG) as s:
        pk = s.generate_keypair()
        return pk, s.export_secret_key()


def sign(sk, digest):
    with oqs.Signature(ALG, secret_key=sk) as s:
        return s.sign(digest)


def digest(cmd, stamp_ns, seq, ttl=500, src=SRC, kid=KID, topic=TOPIC):
    return hashlib.sha256(TwistAdapter().build_canonical_bytes(
        cmd, topic_name=topic, source_id=src, key_id=kid,
        source_stamp_ns=stamp_ns, sequence=seq, ttl_ms=ttl)).digest()


def entry(pub='pub.key', src=SRC, kid=KID, enabled=True, scheme='ML_DSA_44'):
    return dict(source_id=src, key_id=kid, sig_scheme=scheme, public_key_path=pub, enabled=enabled)


def write_store(d, entries, name='trust_store.yaml'):
    p = Path(d) / name
    p.write_text(entries if isinstance(entries, str)
                 else yaml.safe_dump({'trusted_keys': entries}, sort_keys=False), encoding='utf-8')
    return p


def secret_key_for_zero_padded_public_key(rho=bytes(32)):
    """只靠公開資訊，為 pk = rho || 0... 建立可用的簽章金鑰（t1 = 0，所以 s1 = s2 = t0 = 0 即可）。
    編碼依 FIPS 204：rho|K|tr|s1|s2|t0；eta - 0 = 2（3 bits），2^12 - 0 = 4096（13 bits）。"""
    pk = rho + bytes(PK_LEN - 32)

    def pack(value, bits, count):
        return sum(value << (bits * i) for i in range(count)).to_bytes(bits * count // 8, 'little')

    tr = hashlib.shake_256(pk).digest(64)
    sk = rho + bytes(32) + tr + pack(2, 3, 256) * 8 + pack(4096, 13, 256) * 4
    assert len(sk) == SK_LEN
    return sk


_bad = []


def show(case, observed, expected_observation):
    """expected_observation 是報告所宣稱的行為；不一致時腳本以非零結束。"""
    same = observed == expected_observation
    if not same:
        _bad.append(case)
    print(f'{"MATCH   " if same else "MISMATCH"} {case}\n           observed={observed!r}'
          + ('' if same else f' reported={expected_observation!r}'), flush=True)


def finish():
    print(f'SUMMARY mismatches={_bad}')
    sys.exit(1 if _bad else 0)
