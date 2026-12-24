"""The offline evidence checker against test case 1 (SHA-256/192) of RFC 9858, appendix A.1.

The C++ signer and verifier are checked against this Python code by test_channel.py.
"""
import hashlib
import struct

from ros2_pqc_fast import evidence

PUBLIC = bytes.fromhex('''
000000010000000A00000008202122232425262728292a2b2c2d2e2f2c571450aed99cfb4f4ac285da14882796618314
508b12d2''')
MESSAGE = bytes.fromhex('54657374206d65737361676520666f72205348413235362d3139320a')
SIGNATURE = bytes.fromhex('''
0000000000000005000000080b5040a18c1b5cabcbc85b047402ec6294a30dd8da8fc3dae13b9f0875f09361dc77fcc4
481ea463c073716249719193614b835b4694c059f12d3aedd34f3db93f3580fb88743b8b3d0648c0537b7a50e433d7ea
9d6672fffc5f42770feab4f98eb3f3b23fd2061e4d0b38f832860ae76673ad1a1a52a9005dcf1bfb56fe16ff72362761
2f9a48f790f3c47a67f870b81e919d99919c8db48168838cece0abfb683da48b9209868be8ec10c63d8bf80d36498dfc
205dc45d0dd870572d6d8f1d90177cf5137b8bbf7bcb67a46f86f26cfa5a44cbcaa4e18da099a98b0b3f96d5ac8ac375
d8da2a7c248004ba11d7ac775b9218359cddab4cf8ccc6d54cb7e1b35a36ddc9265c087063d2fc6742a7177876476a32
4b03295bfed99f2eaf1f38970583c1b2b616aad0f31cd7a4b1bb0a51e477e94a01bbb4d6f8866e2528a159df3d6ce244
d2b6518d1f0212285a3c2d4a927054a1e1620b5b02aab0c8c10ed48ae518ea73cba81fcfff88bff461dac51e7ab4ca75
f47a6259d24820b9995792d139f61ae2a8186ae4e3c9bfe0af2cc717f424f41aa67f03faedb0665115f2067a46843a4c
bbd297d5e83bc1aafc18d1d03b3d894e8595a6526073f02ab0f08b99fd9eb208b59ff6317e5545e6f9ad5f9c183abd04
3d5acd6eb2dd4da3f02dbc3167b468720a4b8b92ddfe7960998bb7a0ecf2a26a37598299413f7b2aecd39a30cec527b4
d9710c4473639022451f50d01c0457125da0fa4429c07dad859c846cbbd93ab5b91b01bc770b089cfede6f651e86dd7c
15989c8b5321dea9ca608c71fd862323072b827cee7a7e28e4e2b999647233c3456944bb7aef9187c96b3f5b79fb98bc
76c3574dd06f0e95685e5b3aef3a54c4155fe3ad817749629c30adbe897c4f4454c86c490000000ae9ca10eaa811b22a
e07fb195e3590a334ea64209942fbae338d19f152182c807d3c40b189d3fcbea942f44682439b191332d33ae0b761a2a
8f984b56b2ac2fd4ab08223a69ed1f7719c7aa7e9eee96504b0e60c6bb5c942d695f0493eb25f80a5871cffd131d0e04
ffe5065bc7875e82d34b40b69dd9f3c1''')


def test_rfc_9858_sha256_192(monkeypatch):
    monkeypatch.setitem(evidence.CHAINS, 8, (26, 0))  # not used by the channel itself
    identifier, root = PUBLIC[12:28], PUBLIC[28:]
    q, = struct.unpack_from('>I', SIGNATURE, 4)
    end = 12 + 24 * 27
    key = evidence.recover(8, identifier, q, MESSAGE, SIGNATURE[12:end])
    # The rest is the Merkle tree of RFC 8554, which the channel replaces with ML-DSA-44.
    node = 2 ** 5 + q
    value = hashlib.sha256(identifier + struct.pack('>IH', node, 0x8282) + key).digest()[:24]
    for at in range(end + 4, len(SIGNATURE), 24):
        sibling = SIGNATURE[at:at + 24]
        pair = sibling + value if node & 1 else value + sibling
        node //= 2
        value = hashlib.sha256(identifier + struct.pack('>IH', node, 0x8383) + pair).digest()[:24]
    assert node == 1 and value == root
