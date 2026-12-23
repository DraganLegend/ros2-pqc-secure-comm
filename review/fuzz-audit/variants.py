"""因果與掩蓋檢查：在容器內的產品副本植入一個改動，執行對方未修改的 strict 測試。改動只供實驗，不是修正建議。
用法：variants.py 變體名稱..."""
import os, re, shutil, subprocess, sys, tempfile
WS, T = '/ros2_ws/src', '/src/review/phase2-fuzz'
SCHEMA = '            elif msg.payload_schema != self._expected_payload_schema:'
CB = '    def _on_signed_twist(self, msg: SignedTwist) -> None:\n'
SUB = '            self._on_signed_twist,\n            secure_qos,\n'
RAW = '''    def _raw(self, raw):
        from rclpy.serialization import deserialize_message
        def reject():
            e = VerificationEvent(); e.result_code = RESULT_SCHEMA_ERROR; self._event_publisher.publish(e)
        try:
            msg = deserialize_message(raw, SignedTwist)
        except Exception:
            BAD
        import cdr
        if STRICT and any(b'\\0' in cdr.parse(bytes(raw))[k] for k in ('schema', 'source', 'key')):
            return reject()
        self._on_signed_twist(msg)

'''
def raw(bad, strict): return [(SUB, '            self._raw,\n            secure_qos,\n            raw=True,\n'), (CB, RAW.replace('BAD', bad).replace('STRICT', strict) + CB)]
V = {
    '未改動的副本': [],
    '修正A：拒絕 nanosec >= 1e9': [(SCHEMA, '            elif msg.source_stamp.nanosec >= 10**9:\n                result_code = RESULT_SCHEMA_ERROR\n' + SCHEMA)],
    '修正B：拒絕未來時間戳': [('elif age_ns > int(msg.ttl_ms) * 1_000_000:', 'elif source_stamp_ns > now_ns or age_ns > int(msg.ttl_ms) * 1_000_000:')],
    '修正C：無法解碼時發出事件': raw('return reject()', 'False'),
    '修正D：wire 字串內含 NUL 就拒絕': raw('return', 'True'),
    # 掩蓋檢查：漏洞已修掉，但引入另一個錯誤。理想的測試應顯示成新的失敗
    '掩蓋1：修正A，但多發一筆事件': [(SCHEMA, '            elif msg.source_stamp.nanosec >= 10**9:\n                result_code = RESULT_SCHEMA_ERROR\n                self._event_publisher.publish(VerificationEvent())\n' + SCHEMA)],
    '掩蓋3：節點就緒但完全不處理訊息': [(CB, CB + '        return\n')],
    '掩蓋2：收到無法解碼的封包就結束行程': raw('__import__("os")._exit(3)', 'False'),
}
def run(env, *a):
    r = subprocess.run([sys.executable, '-m', 'pytest', '-p', 'no:cacheprovider', '--hypothesis-seed=5', *a], env=env, cwd=T, capture_output=True, text=True, errors='replace')
    return r.stdout + r.stderr
for name in sys.argv[1:]:
    root = tempfile.mkdtemp()
    for p in ('ros2_pqc_crypto', 'ros2_pqc_verifier'): shutil.copytree(f'{WS}/{p}/{p}', f'{root}/{p}')
    path = f'{root}/ros2_pqc_verifier/verifier_node.py'; s = open(path).read()
    for a, b in V[name]:
        assert s.count(a) == 1, (name, a); s = s.replace(a, b)
    open(path, 'w').write(s)
    env = {**os.environ, 'PYTHONPATH': root + ':' + os.environ['PYTHONPATH'], 'VERIFIER_MODULE': '1', 'ARTIFACTS': root}
    out = [f'== {name}']
    for f in ('test_verifier_props.py', 'test_live_props.py')[name.startswith('掩蓋3'):]:
        t = run(env, '-v', '-rxX', '--tb=no', f, '-k', 'strict' if not name.startswith('掩蓋3') else '')
        out += ['  ' + re.sub(r'\s+\[\s*\d+%\]$', '', x).split('::')[1] for x in t.splitlines() if re.match(r'\S+::\S+ (XFAIL|XPASS|PASS|FAIL|ERROR)', x)] or [t[-1500:]]
        t = run(env, '--runxfail', '--tb=short', f, '-k', 'strict')
        out += ['    關閉 xfail：' + x.strip() for x in t.splitlines() if re.match(r'(\S+\.py:\d+: in|E   (Assert|assert|\w+Error))', x) and not re.search(r'py:(89|100): in', x)]
    if name[:3] in ('掩蓋1', '掩蓋2'):
        r = subprocess.run([sys.executable, 'live_cdr_fuzz.py', '7', '300'], env=env, cwd=T, capture_output=True, text=True, errors='replace')
        out.append(f'  其他測試是否抓到：live_cdr_fuzz rc={r.returncode} ' + next((x for x in (r.stdout + r.stderr).splitlines() if x.startswith(('FAIL', 'PASS', 'AssertionError'))), '')[:160])
        t = run({**env, 'EXAMPLES': '0.3', 'NO_SHRINK': '1'}, '--tb=no', 'test_verifier_props.py', '-k', 'not strict')
        out.append('  其他測試是否抓到：test_verifier_props 非 strict ' + t.strip().splitlines()[-1])
    print('\n'.join(out), flush=True)
