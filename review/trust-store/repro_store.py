"""元件層：直接呼叫產品的 TrustStore、generate_demo_keys 與 OqsMlDsa44Backend。"""
import os
import stat
import tempfile
import threading
from pathlib import Path

import oqs
from geometry_msgs.msg import Twist

from common import (ALG, KID, PK_LEN, SRC, digest, entry, finish, keypair,
                    secret_key_for_zero_padded_public_key, show, sign, write_store)
from ros2_pqc_crypto import generate_demo_keys as gen
from ros2_pqc_crypto.key_store import TrustStore, load_key_bytes
from ros2_pqc_crypto.oqs_backend import OqsMlDsa44Backend

print('oqs wrapper 檔案', oqs.__file__, 'liboqs', oqs.oqs_version())
pk, sk = keypair()
pk2, sk2 = keypair()


def load(text_or_entries, src=SRC, kid=KID, scheme=1):
    """回傳 TRUSTED / TRUSTED(pk2) / NOT_TRUSTED / 例外類別名稱。"""
    d = Path(tempfile.mkdtemp())
    (d / 'pub.key').write_bytes(pk)
    (d / 'pub2.key').write_bytes(pk2)
    try:
        got = TrustStore.from_file(write_store(d, text_or_entries)).get_public_key(
            source_id=src, key_id=kid, sig_scheme=scheme)
    except Exception as exc:
        return type(exc).__name__
    return {None: 'NOT_TRUSTED', pk: 'TRUSTED', pk2: 'TRUSTED(pk2)'}[got]


def raw(enabled_line, extra=''):
    return (f'trusted_keys:\n- source_id: {SRC}\n  key_id: {KID}\n  sig_scheme: ML_DSA_44\n'
            f'  public_key_path: pub.key\n  {enabled_line}\n{extra}')


print('\n## TS-01 enabled 的型別')
for v, want in [('false', 'NOT_TRUSTED'), ('no', 'NOT_TRUSTED'), ('off', 'NOT_TRUSTED'), ('0', 'NOT_TRUSTED'),
                ('null', 'NOT_TRUSTED'), ('"false"', 'TRUSTED'), ("'no'", 'TRUSTED'), ('"0"', 'TRUSTED'),
                ('disabled', 'TRUSTED'), ('revoked', 'TRUSTED'), ('n', 'TRUSTED'), ('[false]', 'TRUSTED')]:
    show(f'enabled: {v}', load(raw(f'enabled: {v}')), want)

print('\n## TS-02 重複項目與未知欄位')
show('同 id 兩筆：先 disabled、後 enabled', load([entry(enabled=False), entry()]), 'TRUSTED')
show('同 id 兩筆：先 enabled、後 disabled', load([entry(), entry(enabled=False)]), 'NOT_TRUSTED')
show('同 id 兩筆不同公鑰：後者生效', load([entry(), entry(pub='pub2.key')]), 'TRUSTED(pk2)')
show('同一筆內 enabled 重複：false 後 true', load(raw('enabled: false\n  enabled: true')), 'TRUSTED')
show('revoked: true 被忽略', load(raw('enabled: true\n  revoked: true')), 'TRUSTED')
show('not_after 過期日被忽略', load(raw('enabled: true\n  not_after: 2020-01-01')), 'TRUSTED')

print('\n## 對照組：未知、停用、演算法、格式錯誤')
show('enabled 缺漏', load(raw('')), 'NOT_TRUSTED')
show('未知 key_id', load([entry()], kid='nope'), 'NOT_TRUSTED')
show('未知 source_id', load([entry()], src='nope'), 'NOT_TRUSTED')
show('key_id 大小寫不同', load([entry()], kid=KID.upper()), 'NOT_TRUSTED')
show('key_id 尾端空白', load([entry()], kid=KID + ' '), 'NOT_TRUSTED')
show('跨 source 混搭 (A,k2)', load([entry(src='A', kid='k1'), entry(src='B', kid='k2')], src='A', kid='k2'), 'NOT_TRUSTED')
show('查詢 scheme=2', load([entry()], scheme=2), 'NOT_TRUSTED')
show('sig_scheme 未知名稱', load([entry(scheme='RSA')]), 'KeyStoreError')
show('sig_scheme: 99 可載入但不匹配', load([entry(scheme=99)]), 'NOT_TRUSTED')
show('sig_scheme: true 被當成 1', load([entry(scheme=True)]), 'TRUSTED')
show('trusted_keys: null', load('trusted_keys:\n'), 'KeyStoreError')
show('空檔案', load(''), 'NOT_TRUSTED')
show('頂層是 list', load('- a\n'), 'AttributeError')
show('YAML 語法錯誤', load('trusted_keys: [\n'), 'ParserError')
show('YAML python/object tag', load('trusted_keys: !!python/object/apply:os.system ["true"]\n'), 'ConstructorError')
show('source_id 是 list', load([entry(src=['x'])]), 'TypeError')
show('數字 key_id 永遠不匹配字串', load(raw('enabled: true').replace(KID, '1001'), kid='1001'), 'NOT_TRUSTED')
show('一筆壞資料使整份失敗', load([entry(), entry(kid='other', scheme='RSA')]), 'KeyStoreError')

print('\n## TS-03 公鑰檔長度')
d = Path(tempfile.mkdtemp())
(d / 'pub.key').write_bytes(b'')
store = TrustStore.from_file(write_store(d, [entry()]))
got = store.get_public_key(source_id=SRC, key_id=KID, sig_scheme=1)
show('TrustStore 對 0-byte 公鑰檔不報錯，回傳空 bytes', got, b'')
cmd = Twist()
cmd.linear.x = 9.9
dg = digest(cmd, 1, 1)
for label, rho, stored in [('0 bytes', bytes(32), b''), ('前 32 bytes', pk[:32], pk[:32])]:
    forged = sign(secret_key_for_zero_padded_public_key(rho), dg)
    try:
        r = OqsMlDsa44Backend().verify(stored, dg, forged)
    except Exception as exc:
        r = type(exc).__name__
    want = True if os.environ.get('OLD_WRAPPER') else 'ValueError'
    show(f'公鑰檔為{label}，無私鑰者的偽造簽章', r, want)
show('同一偽造簽章對完整公鑰', OqsMlDsa44Backend().verify(pk, dg, forged), False)
if os.environ.get('OLD_WRAPPER'):
    finish()

print('\n## TS-05 權限')
d = Path(tempfile.mkdtemp())
(d / 'pub.key').write_bytes(pk)
p = write_store(d, [entry()])
for f in (d, d / 'pub.key', p):
    f.chmod(0o777)
show('0777 的 store 與公鑰', bool(TrustStore.from_file(p).get_public_key(source_id=SRC, key_id=KID, sig_scheme=1)), True)
k = d / 'priv.key'
k.write_bytes(sk)
k.chmod(0o644)
show('0644 私鑰由 load_key_bytes 載入', load_key_bytes(k) == sk, True)

print('\n## TS-06 私鑰建立時的權限窗口')
os.umask(0o022)
modes = []
orig = Path.chmod


def spy(self, mode, **kw):
    modes.append((oct(stat.S_IMODE(self.stat().st_mode)), self.stat().st_size, oct(mode)))
    return orig(self, mode, **kw)


Path.chmod = spy
d = Path(tempfile.mkdtemp())
os.chmod(d, 0o755)
gen.generate_demo_keys(keys_dir=d, source_id=SRC, key_id=KID, overwrite=False)
Path.chmod = orig
show('chmod 前的 (mode, size) 與目標 mode', modes, [('0o644', 2560, '0o600')])
show('signer 目錄 mode', oct(stat.S_IMODE((d / 'signer').stat().st_mode)), '0o755')
# 真實競爭：另一個 process 以 nobody 身分反覆嘗試讀取，產品程式碼不加任何延遲。
tries, r_fd_w = 200, os.pipe()
dirs = [Path(tempfile.mkdtemp()) for _ in range(tries)]
for x in dirs:
    os.chmod(x, 0o755)
pid = os.fork()
if pid == 0:
    os.setgid(65534)
    os.setuid(65534)
    hits = 0
    for x in dirs:
        while not (x / 'done').exists():
            try:
                fd = os.open(x / 'signer/mldsa44_private.key', os.O_RDONLY)
            except OSError:
                continue
            while not (x / 'done').exists():
                pass
            hits += len(os.read(fd, 4096)) == 2560
            os.close(fd)
            break
    os.write(r_fd_w[1], str(hits).encode())
    os._exit(0)
devnull, out = os.open(os.devnull, os.O_WRONLY), os.dup(1)
import sys
sys.stdout.flush()
os.dup2(devnull, 1)
for x in dirs:
    gen.generate_demo_keys(keys_dir=x, source_id=SRC, key_id=KID, overwrite=False)
    (x / 'done').touch()
sys.stdout.flush()
os.dup2(out, 1)
os.waitpid(pid, 0)
hits = int(os.read(r_fd_w[0], 16))
print(f'           nobody 取得完整私鑰次數: {hits}/{tries}（次數隨排程變動）')
show('nobody 至少一次讀到完整私鑰', hits > 0, True)

print('\n## TS-07 金鑰產生工具')
d = Path(tempfile.mkdtemp())
(d / 'trust').mkdir()
write_store(d / 'trust', [entry()])
try:
    gen.generate_demo_keys(keys_dir=d, source_id=SRC, key_id=KID, overwrite=False)
    r = 'ok'
except FileExistsError:
    r = 'FileExistsError'
show('repo 附帶 trust_store.yaml 時，首次產生且不加 --overwrite', r, 'FileExistsError')
write_store(d / 'trust', [entry(src='robot_b', kid='b1'), entry(kid='old', enabled=False)])
gen.generate_demo_keys(keys_dir=d, source_id=SRC, key_id=KID, overwrite=True)
show('--overwrite 後留下的項目', sorted(TrustStore.from_file(d / 'trust/trust_store.yaml')._keys), [(SRC, KID)])
first = (d / 'trust/demo_source_mldsa44_pub.key').read_bytes()
gen.generate_demo_keys(keys_dir=d, source_id='robot_c', key_id='c1', overwrite=True)
show('為不同 source_id 產生時，前一把公鑰仍在', (d / 'trust/demo_source_mldsa44_pub.key').read_bytes() == first, False)

# verifier 每則訊息都重讀公鑰檔，而產生工具以 write_bytes 直接覆寫（先截斷再寫入）。
store = TrustStore.from_file(d / 'trust/trust_store.yaml')
rd, wr = os.pipe()
sys.stdout.flush()
pid = os.fork()
if pid == 0:
    short = total = 0
    while not (d / 'done').exists():
        total += 1
        short += len(store.get_public_key(source_id='robot_c', key_id='c1', sig_scheme=1)) != PK_LEN
    os.write(wr, f'{short} {total}'.encode())
    os._exit(0)
os.dup2(devnull, 1)
for _ in range(1000):
    gen.generate_demo_keys(keys_dir=d, source_id='robot_c', key_id='c1', overwrite=True)
sys.stdout.flush()
os.dup2(out, 1)
(d / 'done').touch()
os.waitpid(pid, 0)
short, total = map(int, os.read(rd, 64).split())
print(f'           1000 次覆寫期間，get_public_key 讀到不完整公鑰: {short}/{total} 次讀取（次數隨排程變動）')
show('覆寫期間至少一次讀到不完整公鑰', short > 0, True)

print('\n## 路徑')
o = Path(tempfile.mkdtemp())
(o / 'x.key').write_bytes(pk2)
show('絕對路徑可指向 store 目錄外', load([entry(pub=str(o / 'x.key'))]), 'TRUSTED(pk2)')
show('../ 可指向 store 目錄外', load([entry(pub=f'../{o.name}/x.key')]), 'TRUSTED(pk2)')
show('公鑰檔不存在：載入成功，查詢時才失敗', load([entry(pub='missing.key')]), 'KeyStoreError')
finish()
