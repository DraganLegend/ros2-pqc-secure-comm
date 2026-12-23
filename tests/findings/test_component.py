"""元件層與行程內測試：不經 DDS 傳輸，結果不依賴時序。

test_p1_NN_*：斷言期望行為，在 b15ff2d 上應失敗。
test_control_p1_NN_*：同一測試架的對照，應通過。
期望行為的依據見 README.md。

一律先建立 verifier 再簽章：否則日後若加入「拒絕早於啟動時間的命令」，測試會因為錯誤的原因通過。
"""
import concurrent.futures as cf
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time

import pytest
from rclpy.parameter import Parameter
from ros2_pqc_crypto import oqs_backend
from ros2_pqc_crypto.generate_demo_keys import generate_demo_keys
from ros2_pqc_crypto.key_store import TrustStore
from ros2_pqc_crypto.replay_window import ReplayWindow

from lib import KEYS, KID, MS, REPO, S, SRC, WS, LocalSigner, LocalVerifier, need, tmpdir, write_store

PUB = KEYS / 'trust/demo_source_mldsa44_pub.key'


# ---------- P1-03 未來時間戳 ----------

def test_p1_03_signer_clock_ahead_does_not_extend_ttl():
    v = LocalVerifier()
    r = v.feed(LocalSigner().sign(offset_ns=60 * S), offset_ns=5 * S)
    assert not r.forwarded, f'signer 時鐘快 60 s、扣留 5 s（TTL 500 ms）仍被接受：{r.code} age_ns={r.event.age_ns}'


def test_p1_03_verifier_clock_step_back_does_not_revive_expired():
    v, m = LocalVerifier(), LocalSigner().sign()
    need(v.feed(m, offset_ns=3 * S).code == 'EXPIRED', '前置：3 s 後應為 EXPIRED')
    r = v.feed(m, offset_ns=-10 * S)
    assert not r.forwarded, f'已判 EXPIRED 的訊息在時鐘倒退 10 s 後被接受：{r.code} age_ns={r.event.age_ns}'


def test_control_p1_03_normal_clock():
    s, v = LocalSigner(), LocalVerifier()
    assert v.feed(s.sign()).code == 'OK'
    assert v.feed(s.sign(), offset_ns=5 * S).code == 'EXPIRED'


# ---------- P1-05 重排 ----------

def test_p1_05_older_go_not_executed_after_newer_stop():
    v, s = LocalVerifier(), LocalSigner()
    go, halt = s.sign(1.0), s.sign(0.0)
    need(v.feed(halt).forwarded, '前置：stop 應被接受')
    r = v.feed(go)
    assert not r.forwarded, f'stop 之後，較舊的 go 仍被執行：{r.code}，順序 {[m.linear.x for m in v.forwarded]}'


def test_control_p1_05_in_order():
    s, v = LocalSigner(), LocalVerifier()
    assert [v.feed(s.sign(x)).code for x in (1.0, 0.0)] == ['OK', 'OK']


# ---------- P1-06 跨機器人 ----------

def test_p1_06_command_for_robot_a_not_accepted_by_robot_b():
    a, b = LocalVerifier(ns='/robot_a'), LocalVerifier(ns='/robot_b')
    m = LocalSigner(ns='/robot_a').sign(1.0)
    need(a.feed(m).forwarded, '前置：robot_a 應接受自己的命令')
    r = b.feed(m)
    assert not r.forwarded, f'給 robot_a 的命令被 robot_b 執行：{r.code}'


def test_control_p1_06_different_topic_name_is_rejected():
    b = LocalVerifier(ns='/robot_b', topic_name='/robot_b/cmd_vel/raw')
    r = b.feed(LocalSigner(ns='/robot_a').sign(1.0))
    assert (r.code, r.forwarded) == ('DIGEST_MISMATCH', False)


# ---------- P1-08 舊高序號 ----------

def test_p1_08_old_session_message_does_not_block_new_session():
    old = LocalSigner()
    last = [old.sign() for _ in range(200)][-1]
    v = LocalVerifier()                      # verifier 重啟
    v.feed(last)                             # 攻擊者重放舊 session 的一筆；接受與否都可以
    new = LocalSigner()                      # signer 重啟，序號從頭開始
    codes = [v.feed(new.sign()).code for _ in range(20)]
    assert codes == ['OK'] * 20, f'舊 session 的一筆 seq={last.sequence} 使新 session 被拒：{codes[:3]}...'


def test_control_p1_08_clean_double_restart():
    v, new = LocalVerifier(), LocalSigner()
    assert [v.feed(new.sign()).code for _ in range(20)] == ['OK'] * 20


# ---------- P1-10、P1-11 trust store 解析 ----------

def store_accepts(body):
    """body 是接在必要欄位之後的 YAML。拒絕載入與不信任都算「不接受」。"""
    p = tmpdir() / 'trust_store.yaml'
    p.write_text(body)
    try:
        return TrustStore.from_file(p).get_public_key(source_id=SRC, key_id=KID, sig_scheme=1) is not None
    except Exception:
        return False


def entry(tail):
    return (f'- source_id: {SRC}\n  key_id: {KID}\n  sig_scheme: ML_DSA_44\n  public_key_path: {PUB}\n'
            + ''.join(f'  {line}\n' for line in tail))


@pytest.mark.parametrize('value', ['"false"', "'no'", 'disabled', 'revoked'])
def test_p1_10_non_boolean_enabled_is_not_trusted(value):
    ok = store_accepts('trusted_keys:\n' + entry([f'enabled: {value}']))
    assert not ok, f'enabled: {value} 的金鑰仍被信任'


def test_control_p1_10_boolean_enabled():
    assert store_accepts('trusted_keys:\n' + entry(['enabled: true']))
    assert not store_accepts('trusted_keys:\n' + entry(['enabled: false']))


AMBIGUOUS = {
    'duplicate_id': entry(['enabled: false']) + entry(['enabled: true']),
    'revoked': entry(['enabled: true', 'revoked: true']),
    'not_after': entry(['enabled: true', 'not_after: 2020-01-01']),
}


@pytest.mark.parametrize('case', AMBIGUOUS)
def test_p1_11_ambiguous_or_unknown_fields_are_not_silently_trusted(case):
    assert not store_accepts('trusted_keys:\n' + AMBIGUOUS[case]), f'{case}：金鑰仍被信任，沒有錯誤'


def test_control_p1_11_distinct_ids_load():
    other = entry(['enabled: false']).replace(KID, 'another_key')
    assert store_accepts('trusted_keys:\n' + other + entry(['enabled: true']))


# ---------- P1-12 公鑰長度（只測 PROVEN 的部分） ----------

def verify_with_unchecked_wrapper(monkeypatch, size):
    """公鑰檔截成 size bytes，並以「不檢查長度、一律回報通過」的替身取代 oqs.Signature。

    回傳 (是否轉送, 交給 wrapper 的公鑰長度)。這只測產品自己有沒有檢查長度，不是重現 TS-03 的偽造。
    """
    d, reached = tmpdir(), []
    (d / 'pub.key').write_bytes(PUB.read_bytes()[:size])
    v = LocalVerifier(trust_store_path=write_store(d / 'trust_store.yaml', {'public_key_path': 'pub.key'}))
    m = LocalSigner().sign()

    class Unchecked:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def verify(self, message, signature, public_key):
            reached.append(len(public_key))
            return True
    monkeypatch.setattr(oqs_backend.oqs, 'Signature', Unchecked)
    return v.feed(m).forwarded, reached


@pytest.mark.parametrize('size', [0, 32, 1311])
def test_p1_12_wrong_length_public_key_is_rejected_by_product(monkeypatch, size):
    forwarded, reached = verify_with_unchecked_wrapper(monkeypatch, size)
    assert not reached and not forwarded, f'產品把 {reached[0]} bytes 的公鑰（應為 1312）直接交給 liboqs-python'


def test_p1_12_dockerfile_pins_liboqs_python():
    text = (REPO / 'Dockerfile').read_text().replace('\\\n', ' ')
    line = need(next((x for x in text.splitlines() if 'liboqs-python' in x), None), 'Dockerfile 沒有 liboqs-python')
    pinned = re.search(r'--branch|checkout|liboqs-python(\.git)?@|liboqs-python==|\b[0-9a-f]{40}\b', line)
    assert pinned, f'liboqs-python 沒有固定版本：{line.strip()}'


def test_control_p1_12_full_length_key_and_pinned_liboqs(monkeypatch):
    assert verify_with_unchecked_wrapper(monkeypatch, 1312) == (True, [1312])
    assert '--branch "$LIBOQS_VERSION"' in (REPO / 'Dockerfile').read_text()


# ---------- P1-13、P1-37 金鑰工具 ----------

def watch_lines(fn, probe):
    """逐行追蹤 fn 及其呼叫，在每一行之後執行 probe。確定性地觀察中間狀態，不靠競爭時機。"""
    def tracer(frame, event, arg):
        probe()
        return tracer
    sys.settrace(tracer)
    try:
        fn()
    finally:
        sys.settrace(None)


def keygen(d, **kw):
    generate_demo_keys(**{**dict(keys_dir=d, source_id=SRC, key_id=KID, overwrite=True), **kw})


def test_p1_13_private_key_is_never_readable_by_others():
    d, seen = tmpdir(), set()
    key = d / 'signer/mldsa44_private.key'
    old = os.umask(0o022)
    watching = [True]

    def probe():
        if watching[0]:
            watching[0] = False              # 避免追蹤 probe 自己
            try:
                st = os.stat(key)
                if st.st_size and st.st_mode & 0o077:
                    seen.add((oct(stat.S_IMODE(st.st_mode)), st.st_size))
            except FileNotFoundError:
                pass
            watching[0] = True
    try:
        watch_lines(lambda: keygen(d), probe)
    finally:
        os.umask(old)
    need(key.stat().st_size == 2560, '前置：私鑰應已產生')
    assert not seen, f'私鑰已有內容時的權限：{sorted(seen)}'


def test_control_p1_13_final_mode():
    d = tmpdir()
    keygen(d)
    assert stat.S_IMODE((d / 'signer/mldsa44_private.key').stat().st_mode) == 0o600


def test_p1_37_overwrite_keeps_unrelated_trust_entries():
    d = tmpdir()
    keygen(d)
    p = d / 'trust/trust_store.yaml'
    write_store(p, {}, {'source_id': 'robot_b', 'key_id': 'b1'})
    keygen(d)
    left = [k for k in (('robot_b', 'b1'), (SRC, KID))
            if TrustStore.from_file(p).get_public_key(source_id=k[0], key_id=k[1], sig_scheme=1)]
    assert ('robot_b', 'b1') in left, f'更新 {SRC} 的金鑰後，robot_b 的信任項目消失；剩下 {left}'


def test_p1_37_public_key_is_replaced_atomically():
    d, sizes = tmpdir(), set()
    keygen(d)
    pub, busy = d / 'trust/demo_source_mldsa44_pub.key', [False]

    def probe():
        if not busy[0]:
            busy[0] = True
            sizes.add(os.stat(pub).st_size if os.path.exists(pub) else None)
            busy[0] = False
    watch_lines(lambda: keygen(d), probe)
    assert sizes == {1312}, f'覆寫期間，執行中的 verifier 可讀到的公鑰大小：{sizes}'


def test_control_p1_37_regenerated_entry_is_usable():
    d = tmpdir()
    keygen(d)
    keygen(d)
    assert TrustStore.from_file(d / 'trust/trust_store.yaml').get_public_key(source_id=SRC, key_id=KID, sig_scheme=1)


# ---------- P1-14 .gitignore ----------

def not_ignored(paths):
    d = tmpdir()
    subprocess.run(['git', 'init', '-q', d], check=True)
    shutil.copy(REPO / '.gitignore', d / '.gitignore')
    r = subprocess.run(['git', '-C', d, 'check-ignore', '--stdin'], input='\n'.join(paths), capture_output=True, text=True)
    need(r.returncode in (0, 1), r.stderr)
    return [p for p in paths if p not in r.stdout.splitlines()]


def test_p1_14_gitignore_covers_private_key_paths():
    left = not_ignored(['src/keys/signer/backup/x.key', 'demo_keys/signer/mldsa44_private.key',
                        'src/keys/signer/mldsa44_private.key.bak'])
    assert left == [], f'未被忽略的私鑰路徑：{left}'


def test_control_p1_14_default_path_is_ignored():
    assert not_ignored(['src/keys/signer/mldsa44_private.key', 'src/keys/signer/README.md']) == ['src/keys/signer/README.md']


# ---------- P1-22 非有限值 ----------

@pytest.mark.parametrize('value', [math.nan, math.inf, -math.inf])
def test_p1_22_non_finite_command_is_not_forwarded(value):
    v, m = LocalVerifier(), LocalSigner().sign(value)
    if m is not None:                        # signer 拒簽也算符合期望
        v.feed(m)
    assert not v.forwarded, f'linear.x={v.forwarded[0].linear.x} 以已驗證命令轉送'


def test_control_p1_22_extreme_finite_value():
    v = LocalVerifier()
    assert v.feed(LocalSigner().sign(1.7976931348623157e308)).code == 'OK'
    assert math.isfinite(v.forwarded[0].linear.x)


# ---------- P1-25、P1-26、P1-27 TTL ----------

def test_p1_25_verifier_caps_ttl():
    v, s = LocalVerifier(), LocalSigner()
    s.node._ttl_ms = 2**32 - 1               # 直接設定，避免只因 signer 端檢查而通過
    r = v.feed(s.sign(), offset_ns=86400 * S)
    assert not r.forwarded, f'一天前簽的命令仍被執行：{r.code}，ttl_ms={2**32 - 1}'


def test_control_p1_25_default_ttl_expires():
    r = LocalVerifier().feed(LocalSigner().sign(), offset_ns=86400 * S)
    assert r.code == 'EXPIRED'


def stalled(stall_ns):
    v = LocalVerifier()
    real = v.node._backend.verify
    called = []

    def slow(*a):
        called.append(1)
        v.node.clk.offset += stall_ns
        return real(*a)
    v.node._backend.verify = slow
    r = v.feed(LocalSigner().sign())
    need(called, '注入的停頓沒有被執行')
    return r


def test_p1_26_ttl_checked_at_publish_time():
    r = stalled(2 * S)
    assert not r.forwarded, f'驗章途中停頓 2 s（TTL 500 ms）後仍發佈：{r.code} age_ns={r.event.age_ns}'


def test_control_p1_26_short_stall():
    assert stalled(50 * MS).code == 'OK'


def test_p1_27_ttl_change_is_applied_or_refused():
    s = LocalSigner()
    res = s.node.set_parameters([Parameter('ttl_ms', value=50)])[0]
    got = s.sign().ttl_ms
    assert got == 50 or not res.successful, f'設定 ttl_ms=50 回報成功，但簽出的訊息仍為 {got}'


def test_control_p1_27_ttl_at_startup():
    assert LocalSigner(ttl_ms=50).sign().ttl_ms == 50


# ---------- P1-32 至 P1-35 wire 表示與事件 ----------

def test_p1_32_non_normalised_stamp_is_rejected():
    v, m = LocalVerifier(), LocalSigner().sign()
    m.source_stamp.sec -= 1
    m.source_stamp.nanosec += S
    r = v.feed(m)
    assert not r.forwarded, f'nanosec={m.source_stamp.nanosec} 超出 [0, 1e9) 仍為 {r.code}'


def test_control_p1_32_changed_instant_is_rejected():
    m = LocalSigner().sign()
    m.source_stamp.sec -= 1
    assert LocalVerifier().feed(m).code == 'DIGEST_MISMATCH'


def test_p1_33_header_is_protected_or_documented():
    v, m = LocalVerifier(), LocalSigner().sign()
    m.header.frame_id = 'forged'
    m.header.stamp.sec += 100000
    r = v.feed(m)
    docs = [REPO / f'docs/{n}_{lang}.md' for n in ('message_spec', 'threat_model') for lang in ('zh', 'en')]
    documented = [d.name for d in docs for line in d.read_text().splitlines()
                  if re.search(r'\bheader\b', line) and line.strip() != 'std_msgs/Header header']
    assert not r.forwarded or documented, f'竄改 header 後為 {r.code}，且規格與威脅模型都沒有說明 header 不受保護'


def test_control_p1_33_signed_field_is_protected():
    m = LocalSigner().sign()
    m.command.linear.x += 1
    assert LocalVerifier().feed(m).code == 'DIGEST_MISMATCH'


def test_p1_34_negative_stamp_is_reported_as_input_error():
    v, m = LocalVerifier(), LocalSigner().sign()
    m.source_stamp.sec, m.source_stamp.nanosec = -1, 0
    r = v.feed(m)
    need(not r.forwarded, '負時間戳不應被接受')
    assert r.code != 'INTERNAL_ERROR', f'畸形輸入被回報為內部錯誤：{r.event.reason}'


def test_control_p1_34_bad_version_is_reported_as_schema_error():
    m = LocalSigner().sign()
    m.payload_version = 2
    assert LocalVerifier().feed(m).code == 'SCHEMA'


@pytest.mark.parametrize('field', ['source_id', 'payload_schema'])
@pytest.mark.parametrize('value', ['A' * 2**22, 'x\n[INFO] fake \x1b[31m'], ids=['4MiB', 'ansi'])
def test_p1_35_event_strings_are_bounded_and_printable(value, field):
    m = LocalSigner().sign()
    setattr(m, field, value)
    e = LocalVerifier().feed(m).event
    size = len(e.reason) + len(e.source_id) + len(e.key_id)
    raw = sum(not c.isprintable() for c in e.reason + e.source_id + e.key_id)
    assert size <= 4096 and raw == 0, f'未受信任的 {field} 使事件含 {size} 字元、{raw} 個控制字元'


def test_control_p1_35_normal_event():
    m = LocalSigner().sign()
    m.source_id = 'unknown'
    r = LocalVerifier().feed(m)
    assert r.code == 'KEY_NOT_TRUSTED' and 'unknown' in r.event.reason and r.event.reason.isprintable()


# ---------- P1-38 重放視窗成本 ----------

def window_cost(size, n=300):
    """視窗填滿後，每筆 check_and_update 的中位數秒數。"""
    w = ReplayWindow(size)
    for i in range(size):
        w.check_and_update('s', 'k', i)
    out = []
    for i in range(size, size + n):
        t = time.perf_counter()
        need(w.check_and_update('s', 'k', i), '新序號應被接受')
        out.append(time.perf_counter() - t)
    return sorted(out)[n // 2]


def test_p1_38_cost_does_not_scale_with_window_size():
    small, big = window_cost(64), window_cost(4096)
    assert big < 8 * small, f'視窗 64→4096（64 倍），每筆 {small * 1e6:.1f}→{big * 1e6:.1f} µs（{big / small:.0f} 倍）'


def test_control_p1_38_same_size_is_stable():
    a, b = window_cost(1024), window_cost(1024)
    assert max(a, b) < 4 * min(a, b)


# ---------- P1-39 既有測試的突變偵測力 ----------

def mutation_results():
    """在 /tmp 的複本上移除 canonical 編碼的各欄位，執行產品 repo 內 ros2_pqc_crypto/test 的全部測試。"""
    pkg = WS / 'src/ros2_pqc_crypto'
    rel = 'ros2_pqc_crypto/adapters/twist_adapter.py'
    code = (pkg / rel).read_text()
    lines = code.split('\n')
    a = next(i for i, x in enumerate(lines) if 'parts = [' in x)
    b = next(i for i in range(a, len(lines)) if lines[i].strip() == ']')
    muts = {'（不改）': code}
    for i in range(a + 1, b):
        muts['移除 ' + lines[i].strip().rstrip(',')] = '\n'.join(lines[:i] + lines[i + 1:])
    muts['字串不加長度'] = code.replace("struct.pack('<I', len(encoded)) + encoded", 'encoded')
    muts['big-endian'] = code.replace("'<", "'>")
    need(len(set(muts.values())) == len(muts) == 17, f'突變數不符：{len(muts)}')

    def run(item):
        d = tmpdir()
        shutil.copytree(pkg / 'ros2_pqc_crypto', d / 'ros2_pqc_crypto')
        (d / rel).write_text(item[1])
        env = {**os.environ, 'PYTHONPATH': f'{d}:{os.environ["PYTHONPATH"]}'}
        env.pop('PQC_RESULTS', None)
        r = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '--rootdir', d,
                            pkg / 'test'], cwd=d, env=env, capture_output=True, text=True)
        need(r.returncode in (0, 1), r.stdout + r.stderr)
        return item[0], r.returncode == 0
    with cf.ThreadPoolExecutor(3) as ex:
        return dict(ex.map(run, muts.items()))


def test_p1_39_existing_tests_detect_encoding_mutations():
    res = mutation_results()
    need(res.pop('（不改）'), '前置：未突變時既有測試應通過')
    need(not all(res.values()), '前置：至少應有一個突變被發現，否則突變沒有生效')
    left = [k for k, passed in res.items() if passed]
    assert left == [], f'{len(left)}/{len(res)} 種突變未被既有測試發現：{left}'


def test_control_p1_39_mutated_package_is_the_one_imported():
    d = tmpdir()
    (d / 'ros2_pqc_crypto').mkdir()
    (d / 'ros2_pqc_crypto/__init__.py').write_text('MARK = 1\n')
    env = {**os.environ, 'PYTHONPATH': f'{d}:{os.environ["PYTHONPATH"]}'}
    r = subprocess.run([sys.executable, '-c', 'import ros2_pqc_crypto as m; print(m.MARK)'], cwd=d, env=env,
                       capture_output=True, text=True)
    assert r.stdout.strip() == '1', r.stderr
