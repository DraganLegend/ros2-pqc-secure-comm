"""查核「編碼：長度用字元數」的收尾錯誤。以 LD_PRELOAD 延遲 rcl_shutdown 50 ms，必然觸發 N-01。
比較：有無突變 × 有無延遲 × 修正前後的 live.py。"""
import os, re, shutil, subprocess, sys, tempfile
WS = '/ros2_ws/src'
NEW, OLD = '/src/review/phase2-fuzz', tempfile.mkdtemp() + '/old'
shutil.copytree(NEW, OLD); shutil.copy('/tmp/live_old.py', OLD + '/live.py')

def copy(mutant):
    root = tempfile.mkdtemp()
    for p in ('ros2_pqc_crypto', 'ros2_pqc_verifier'): shutil.copytree(f'{WS}/{p}/{p}', f'{root}/{p}')
    if mutant:
        f = f'{root}/ros2_pqc_crypto/adapters/twist_adapter.py'; s = open(f).read()
        assert s.count('len(encoded)') == 1; open(f, 'w').write(s.replace('len(encoded)', 'len(value)'))
    return root

def one(name, mutant, delay, here, times):
    root = copy(mutant)
    env = {**os.environ, 'PYTHONPATH': root + ':' + os.environ['PYTHONPATH'], 'VERIFIER_MODULE': '1', 'EXAMPLES': '0.15', 'NO_SHRINK': '1'}
    if delay: env |= {'LD_PRELOAD': '/tmp/shim.so', 'N01_SHUTDOWN_US': '50000'}
    seen = {}
    for i in range(times):
        r = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-s', '-p', 'no:cacheprovider', f'--hypothesis-seed={7 + i}', 'test_live_props.py', '-k', 'sequences'],
                           env=env, cwd=here, capture_output=True, text=True, errors='replace')
        t = r.stdout + r.stderr
        k = (re.sub(r' in [\d.]+s.*', '', t.strip().splitlines()[-1]), '收尾 TimeoutExpired' if 'subprocess.TimeoutExpired' in t else '',
             '改用 SIGKILL' if '改用 SIGKILL' in t else '', 'AssertionError' if 'AssertionError' in t else '')
        seen[k] = seen.get(k, 0) + 1
    print(name, *(f'\n    {n}/{times} ' + '；'.join(x for x in k if x) for k, n in seen.items()), flush=True)

which = sys.argv[1]
if which == 'a':
    one('未改動產品 + 延遲 + 修正前 live.py', 0, 1, OLD, 2)
    one('突變      + 延遲 + 修正前 live.py', 1, 1, OLD, 2)
elif which == 'b':
    one('未改動產品 + 延遲 + 修正後 live.py', 0, 1, NEW, 2)
    one('突變      + 延遲 + 修正後 live.py', 1, 1, NEW, 2)
else:
    one('突變      + 無延遲 + 修正前 live.py', 1, 0, OLD, 8)
    # 節點 property 抓不到這個突變的原因：它產生的字串全是 ASCII，字元數等於 byte 數
    sys.path.insert(0, NEW)
    from hypothesis import given, settings
    from harness import Keys
    from ops import build
    from strategies import ops
    keys, n = Keys(), [0, 0]
    @settings(max_examples=1000, database=None, deadline=None)
    @given(ops(max_size=18, live=True))
    def t(seq):
        h = []
        for op in seq:
            m = build(op, keys, 10**18, h); n[0] += 1
            n[1] += not all(x.isascii() for x in (m.schema, m.source, m.key))
    t(); print(f'節點 property 產生 {n[0]} 筆訊息，含非 ASCII 字串的有 {n[1]} 筆')
