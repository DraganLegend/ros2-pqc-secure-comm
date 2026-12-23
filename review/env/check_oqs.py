"""liboqs / liboqs-python 的 ML-DSA-44 冒煙測試，含反例。金鑰只存在記憶體。"""
import hashlib
import statistics
import time

import oqs

ALG = 'ML-DSA-44'
print('liboqs', oqs.oqs_version(), '| liboqs-python', oqs.oqs_python_version())
print('enabled sigs:', oqs.get_enabled_sig_mechanisms())

with oqs.Signature(ALG) as signer:
    pub = signer.generate_keypair()
    sec = signer.export_secret_key()
with oqs.Signature(ALG) as other:
    other_pub = other.generate_keypair()

msg = hashlib.sha256(b'environment check').digest()
with oqs.Signature(ALG, secret_key=sec) as signer:
    sig = signer.sign(msg)
print('sizes pub/sec/sig:', len(pub), len(sec), len(sig))
assert (len(pub), len(sec), len(sig)) == (1312, 2560, 2420)  # FIPS 204 ML-DSA-44


def verify(message, signature, key):
    with oqs.Signature(ALG) as v:
        return v.verify(message, signature, key)


bad_msg = bytes([msg[0] ^ 1]) + msg[1:]
bad_sig = bytes([sig[0] ^ 1]) + sig[1:]
results = {
    'valid': verify(msg, sig, pub),
    'tampered message': verify(bad_msg, sig, pub),
    'tampered signature': verify(msg, bad_sig, pub),
    'wrong public key': verify(msg, sig, other_pub),
}
print(results)
assert list(results.values()) == [True, False, False, False]


def timed(fn, n=1000):
    out = []
    for _ in range(n):
        t = time.perf_counter_ns()
        fn()
        out.append((time.perf_counter_ns() - t) / 1000)
    out.sort()
    return f'n={n} p50={statistics.median(out):.0f}us p99={out[int(n * .99)]:.0f}us max={out[-1]:.0f}us'


def sign():
    with oqs.Signature(ALG, secret_key=sec) as s:
        s.sign(msg)


# 與 oqs_backend.py 相同：每次呼叫都新建 oqs.Signature 物件
print('sign  ', timed(sign))
print('verify', timed(lambda: verify(msg, sig, pub)))
print('OQS CHECK PASSED')
