#!/usr/bin/env python3
"""獨立反駁檢查：不沿用原作者腳本，直接對產品 API 做最小測試。
不含任何簽章偽造；TS-03 只做「錯長度公鑰是否被現行 wrapper 拒絕」的防禦性檢查。
用法：在容器內 source install/setup.bash 後 python3 checks.py"""
import os
import stat
import tempfile
from pathlib import Path

import oqs
import yaml

from ros2_pqc_crypto import generate_demo_keys as gen
from ros2_pqc_crypto.key_store import TrustStore, load_key_bytes
from ros2_pqc_crypto.oqs_backend import OqsMlDsa44Backend

print('wrapper', oqs.__file__, 'liboqs', oqs.oqs_version())
R = []
def ck(name, got, want):
    ok = got == want
    R.append(ok)
    print(f'{"OK  " if ok else "FAIL"} {name}: got={got!r}' + ('' if ok else f' want={want!r}'))

with oqs.Signature('ML-DSA-44') as s:
    pk = s.generate_keypair(); sk = s.export_secret_key()
pk2 = None
with oqs.Signature('ML-DSA-44') as s:
    pk2 = s.generate_keypair()

def store(entries, extra_dir_files=None):
    d = Path(tempfile.mkdtemp())
    (d / 'pub.key').write_bytes(pk)
    (d / 'pub2.key').write_bytes(pk2)
    for n, b in (extra_dir_files or {}).items():
        (d / n).write_bytes(b)
    (d / 'ts.yaml').write_text(entries if isinstance(entries, str)
        else yaml.safe_dump({'trusted_keys': entries}, sort_keys=False))
    return d

def trusted(entries, sid='demo_source', kid='k1', scheme=1, **kw):
    d = store(entries, **kw)
    try:
        r = TrustStore.from_file(d / 'ts.yaml').get_public_key(source_id=sid, key_id=kid, sig_scheme=scheme)
    except Exception as e:
        return type(e).__name__
    return {None: 'NO', pk: 'YES', pk2: 'YES_pk2'}.get(r, f'YES_other({len(r) if r else r})')

def E(enabled=True, sid='demo_source', kid='k1', pub='pub.key', scheme='ML_DSA_44'):
    return dict(source_id=sid, key_id=kid, sig_scheme=scheme, public_key_path=pub, enabled=enabled)

print('\n# TS-01 enabled 以 bool() 解析')
ck('enabled: false -> 停用', trusted([E(enabled=False)]), 'NO')
ck("字串 'false' -> 仍啟用", trusted('trusted_keys:\n- {source_id: demo_source, key_id: k1, sig_scheme: ML_DSA_44, public_key_path: pub.key, enabled: "false"}\n'), 'YES')
ck("字串 revoked -> 仍啟用", trusted('trusted_keys:\n- {source_id: demo_source, key_id: k1, sig_scheme: ML_DSA_44, public_key_path: pub.key, enabled: revoked}\n'), 'YES')

print('\n# TS-02 重複 id 後者覆蓋；revoked/not_after 被忽略')
ck('先停用後啟用 -> 啟用', trusted([E(enabled=False), E()]), 'YES')
ck('兩筆不同公鑰 -> 後者', trusted([E(), E(pub='pub2.key')]), 'YES_pk2')
ck('revoked: true 被忽略', trusted([dict(**E(), **{})] and [{**E(), 'revoked': True}]), 'YES')

print('\n# TS-03(防禦面) 現行 wrapper 是否拒絕錯長度公鑰（不做偽造）')
be = OqsMlDsa44Backend()
try:
    r = be.verify(b'', b'0' * 32, b'0' * 2420)  # 0-byte 公鑰、隨意 digest 與 signature
    r = f'returned {r}'
except Exception as e:
    r = type(e).__name__
ck('0-byte 公鑰 verify -> 現行 wrapper 應丟 ValueError', r, 'ValueError')
# 產品是否自己檢查長度（而非仰賴 wrapper）
d = store([E()], extra_dir_files={'pub.key': b''})
got = TrustStore.from_file(d / 'ts.yaml').get_public_key(source_id='demo_source', key_id='k1', sig_scheme=1)
ck('get_public_key 對 0-byte 公鑰不檢查長度，回傳空 bytes', got, b'')

print('\n# TS-05 不檢查檔案權限')
d = store([E()])
for f in (d, d / 'pub.key', d / 'ts.yaml'):
    f.chmod(0o777)
ck('0777 store 與公鑰仍載入', bool(TrustStore.from_file(d / 'ts.yaml').get_public_key(source_id='demo_source', key_id='k1', sig_scheme=1)), True)

print('\n# TS-06 寫入在前、chmod 在後（獨立確認窗口存在）')
os.umask(0o022)
seen = []
orig = Path.chmod
def spy(self, mode, **kw):
    seen.append((oct(stat.S_IMODE(self.stat().st_mode)), self.stat().st_size))
    return orig(self, mode, **kw)
Path.chmod = spy
kd = Path(tempfile.mkdtemp())
gen.generate_demo_keys(keys_dir=kd, source_id='demo_source', key_id='k1', overwrite=True)
Path.chmod = orig
ck('chmod(0600) 當下私鑰已是 2560 bytes 且權限為 0644', seen, [('0o644', 2560)])
ck('signer 目錄未設限制權限（繼承 umask，非 0700）', oct(stat.S_IMODE((kd / 'signer').stat().st_mode)) != '0o700', True)

print('\n# TS-07 --overwrite 整份取代；附帶 trust_store.yaml 使無 --overwrite 首次失敗')
kd = Path(tempfile.mkdtemp()); (kd / 'trust').mkdir(parents=True)
(kd / 'trust/trust_store.yaml').write_text('trusted_keys: []\n')
try:
    gen.generate_demo_keys(keys_dir=kd, source_id='demo_source', key_id='k1', overwrite=False); r = 'ok'
except FileExistsError:
    r = 'FileExistsError'
ck('已有 trust_store.yaml 時不加 --overwrite', r, 'FileExistsError')

print('\n# TS-11 public_key_path 接受絕對路徑與 ../')
out = Path(tempfile.mkdtemp()); (out / 'x.key').write_bytes(pk2)
ck('絕對路徑逃出 store 目錄', trusted([E(pub=str(out / 'x.key'))]), 'YES_pk2')

print(f'\nSUMMARY pass={sum(R)}/{len(R)}')
