"""容器內執行。用法：
  audit.py baseline REPEAT        逐一執行全部測試，記錄失敗斷言的位置與原文
  audit.py repeat N FIX REGEX     套用一組修補（none 表示不套）後重複執行，另存 benchmark 原始資料
  audit.py validity N COUNT RATE  第 3 階段前的有效性檢查，不是延遲量測
  audit.py causal                 每次只套一組最小修補，看哪些發現測試轉為通過
每個工作槽有自己的產品副本與建置，每個端到端測試有自己的行程與 ROS_DOMAIN_ID。
"""
import collections, concurrent.futures as cf, itertools, json, os, queue, re, shutil, subprocess, sys, tempfile, threading

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS, SLOTS = '/tests', 3
domains, lock = itertools.cycle(range(1, 101)), threading.Lock()


def sh(cmd, **kw):
    return subprocess.run(['bash', '-c', cmd], capture_output=True, text=True, **kw)


class Slot:
    def __init__(self, i):
        self.ws = f'/w{i}'
        self.repo = f'{self.ws}/repo'
        os.makedirs(self.ws)
        shutil.copytree('/src', self.repo, ignore=shutil.ignore_patterns('.git', 'review', 'tests'))
        os.symlink('repo/src', f'{self.ws}/src')
        r = sh(f'source /opt/ros/humble/setup.bash && cd {self.ws} && colcon build --symlink-install')
        assert r.returncode == 0, r.stdout + r.stderr
        env = sh(f'source /opt/ros/humble/setup.bash && source {self.ws}/install/setup.bash && env -0').stdout
        self.env = dict(x.split('=', 1) for x in env.split('\0') if '=' in x)
        self.env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONWARNINGS='ignore', PQC_REPO=self.repo, PQC_WS=self.ws,
                        PQC_TEST_KEYS=f'{self.ws}/keys', PYTHONPATH=f'{HERE}:{self.env["PYTHONPATH"]}')
        if os.environ.get('TRANSPORT') != 'default':
            self.env['FASTRTPS_DEFAULT_PROFILES_FILE'] = f'{TESTS}/udp_only.xml'
        r = subprocess.run(['ros2', 'run', 'ros2_pqc_crypto', 'pqc_generate_demo_keys', '--keys-dir', f'{self.ws}/keys'],
                           env=self.env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

    def pytest(self, ids):
        out = tempfile.mktemp(suffix='.jsonl')
        with lock:
            dom = str(next(domains))
        try:
            r = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-p', 'audit_plugin', *ids], cwd=TESTS,
                               env={**self.env, 'AUDIT_OUT': out, 'ROS_DOMAIN_ID': dom}, capture_output=True, text=True, timeout=170)
            tail = r.stdout[-1500:] + r.stderr[-500:]
        except subprocess.TimeoutExpired:
            tail = 'TIMEOUT'
        recs = [json.loads(x) for x in open(out)] if os.path.exists(out) else []
        return recs or [dict(test=i, outcome='no-record', msg=tail) for i in ids]


def collect(slot):
    r = subprocess.run([sys.executable, '-m', 'pytest', '-q', '--collect-only', '-p', 'no:cacheprovider', 'test_component.py',
                        'test_e2e.py', 'test_bench.py'], cwd=TESTS, env=slot.env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
    return [x for x in r.stdout.splitlines() if '::' in x]


num = lambda name: re.search(r'p1_(\d\d)', name).group(1)
with cf.ThreadPoolExecutor(SLOTS) as ex:
    slots = list(ex.map(Slot, range(SLOTS)))
pool = queue.Queue()
for s in slots:
    pool.put(s)
ids = collect(slots[0])
comp = [i for i in ids if i.startswith('test_component')]
e2e = [i for i in ids if i not in comp]


def with_slot(fn, *a):
    s = pool.get()
    try:
        return fn(s, *a)
    finally:
        pool.put(s)


if sys.argv[1] == 'baseline':
    n = int(sys.argv[2])
    late = [i for i in e2e if 'p1_15' in i]
    jobs = [comp] * n + [[i] for _ in range(n) for i in e2e if i not in late]
    with cf.ThreadPoolExecutor(SLOTS) as ex:
        res = list(itertools.chain(*ex.map(lambda j: with_slot(Slot.pytest, j), jobs)))
    for i in late * n:
        res += with_slot(Slot.pytest, [i])
    by = collections.OrderedDict()
    for r in res:
        by.setdefault(r['test'], []).append(r)
    json.dump(by, open('/out/baseline.json', 'w'), ensure_ascii=False, indent=1)
    bad = 0
    for name, rs in sorted(by.items(), key=lambda x: (num(x[0]), 'control' in x[0], x[0])):
        control = name.startswith('test_control')
        where = {(r.get('file'), r.get('line'), r.get('func'), r.get('exc'), r.get('stmt')) for r in rs if r['outcome'] != 'passed'}
        # 目標斷言：在測試函式本體內的 assert 敘述，型別為 AssertionError，且全部次數都在同一行
        target = len(where) == 1 and next(iter(where))[3:] == ('AssertionError', 'Assert') and next(iter(where))[2] == name.split('[')[0]
        good = all(r['outcome'] == 'passed' for r in rs) if control else target and len(rs) == n and all(r['outcome'] == 'failed' and r['when'] == 'call' for r in rs)
        bad += not good
        print(f'{"OK " if good else "BAD"} {name} {sum(r["outcome"] == "passed" for r in rs)}/{len(rs)} passed', sorted(map(str, where)))
        if not control or not good:
            r = next((r for r in rs if r['outcome'] != 'passed'), rs[0])
            print('     斷言:', r.get('source', '')[:400]); print('     訊息:', r.get('msg', '')[:400].replace('\n', ' '))
    find = [k for k in by if not k.startswith('test_control')]
    print(f'發現測試 {len(find)}，對照 {len(by) - len(find)}，不符合預期 {bad}')
elif sys.argv[1] == 'validity':
    # 每種傳輸 ROUNDS 回合，一次只跑一回合，避免互相搶 CPU
    rounds, count, rate = sys.argv[2:5]
    for name in ('udp', 'default'):
        for _ in range(int(rounds)):
            env = {**slots[0].env, 'ROS_DOMAIN_ID': str(next(domains)), 'FASTRTPS_DEFAULT_PROFILES_FILE': f'{TESTS}/udp_only.xml'}
            if name == 'default':
                env.pop('FASTRTPS_DEFAULT_PROFILES_FILE')
            r = subprocess.run([sys.executable, f'{HERE}/validity.py', count, rate], env=env, capture_output=True, text=True, timeout=170)
            print(name, r.stdout.strip() or r.stderr[-1500:], flush=True)
elif sys.argv[1] == 'repeat':
    from fixes import FIXES
    n, fix, rx = int(sys.argv[2]), sys.argv[3], sys.argv[4]
    for s in slots:
        for f, old, new in FIXES[fix][1] if fix != 'none' else []:
            text = open(f'{s.repo}/{f}').read()
            assert text.count(old) == 1
            open(f'{s.repo}/{f}', 'w').write(text.replace(old, new))
    jobs = [[i] for _ in range(n) for i in ids if re.search(rx, i)]
    with cf.ThreadPoolExecutor(SLOTS) as ex:
        res = list(itertools.chain(*ex.map(lambda j: with_slot(Slot.pytest, j), jobs)))
    json.dump(res, open(f'/out/repeat-{fix}-{re.sub(chr(92) + "W+", "_", rx)}.json', 'w'), ensure_ascii=False, indent=1)
    for r in sorted(res, key=lambda r: r['test']):
        v = r.get('evidence', {})
        c, d = v.get('csv', []), v.get('verified', [])
        print(r['outcome'], r['test'], r.get('exc', ''), r.get('msg', '')[:160].replace(chr(10), ' '))
        if v and 'p1_02' in r['test']:
            print('     重啟後 10 筆（命令, 序號, 該序號的 event 次數, 是否執行）', v['second_session'])
        elif v:
            wrong = sorted(set(v['csv_ok']) - set(v['ok_commands']))
            print(f"     測試架探針混入 CSV {v['csv_not_ok']}；結果為 OK 的列中，編號對不到實際通過命令者 {len(wrong)}/{len(v['csv_ok'])}")
            print(f"     CSV {len(c)} 筆 {c[:1]}..{c[-1:]}，實際通過 {len(d)} 筆 {d[:1]}..{d[-1:]}，CSV 編號不在實際通過者 {len(set(c) - set(d))}；"
                  f"最大 e2e {v['top_e2e_ms']:.1f} ms（列 {v['top_row']}），最大間隔 {v['gap_ms']:.0f} ms 後第一筆 seq {v['first_after_gap']}；age>50ms：{v['slow_ages']}")
else:
    from fixes import FIXES
    want = os.environ.get('ONLY', '.')

    def one(slot, name, target, edits):
        saved = {}
        try:
            for f, old, new in edits:
                p = f'{slot.repo}/{f}'
                text = open(p).read()
                saved.setdefault(p, text)
                assert text.count(old) == 1, f'{name}: {f} 中原文出現 {text.count(old)} 次'
                open(p, 'w').write(text.replace(old, new))
            recs = slot.pytest(comp)
            bench = [i for i in e2e if num(i) in ('17', '19', '20')] if target in ('17', '19', '20') else []
            for i in [i for i in e2e if num(i) == target and i not in bench] + bench:
                recs += slot.pytest([i])
            return name, target, recs
        finally:
            for p, text in saved.items():
                open(p, 'w').write(text)
    with cf.ThreadPoolExecutor(SLOTS) as ex:
        futs = [ex.submit(with_slot, one, k, *v) for k, v in FIXES.items() if re.search(want, k)]
        done = [f.result() for f in futs]
    json.dump({n: r for n, _, r in done}, open('/out/causal.json', 'w'), ensure_ascii=False, indent=1)
    for name, target, recs in done:
        find = [r for r in recs if not r['test'].startswith('test_control')]
        mine = [r for r in find if num(r['test']) == target]
        ok = all(r['outcome'] == 'passed' for r in mine)
        extra = sorted({num(r['test']) + ('' if r['outcome'] == 'passed' else '') for r in find if r['outcome'] == 'passed' and num(r['test']) != target})
        broken = [r['test'] for r in recs if r['test'].startswith('test_control') and r['outcome'] != 'passed']
        print(f'{"轉為通過" if ok else "仍失敗  "} {name}: 目標 {sum(r["outcome"] == "passed" for r in mine)}/{len(mine)}；'
              f'同時通過的其他編號 {extra}；失敗的對照 {broken}')
        for r in recs:
            if r in mine and r['outcome'] != 'passed' or r['test'] in broken:
                print('    ', r['test'], r.get('exc'), r.get('msg', '')[:300])
