"""容器內執行：每個端到端測試使用獨立行程與 ROS_DOMAIN_ID，平行執行後彙整成表。

離開碼：0＝所有發現都已修好且對照通過；1＝有發現仍可重現，且其餘正常；2＝對照失敗或測試架錯誤，結果不可採信。
"""
import argparse
import concurrent.futures as cf
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import time

ap = argparse.ArgumentParser()
ap.add_argument('--repeat', type=int, default=1, help='每個測試的執行次數')
ap.add_argument('--jobs', type=int, default=3)
ap.add_argument('-k', default='', help='只跑名稱符合此正規表示式的測試，例如 p1_0[2-7]')
a = ap.parse_args()
os.chdir(os.path.dirname(os.path.abspath(__file__)))
RESULTS = tempfile.mktemp(suffix='.jsonl')
PY = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider']
domains = itertools.cycle(range(1, 101))


def collect(*files):
    out = subprocess.run([*PY, '--collect-only', *files], capture_output=True, text=True)
    ids = [x for x in out.stdout.splitlines() if '::' in x and re.search(a.k, x)]
    if out.returncode:
        sys.exit('COLLECT FAILED\n' + out.stdout + out.stderr)
    return ids


def run(ids):
    env = {**os.environ, 'PQC_RESULTS': RESULTS, 'ROS_DOMAIN_ID': str(next(domains))}
    try:
        r = subprocess.run([*PY, *ids], env=env, capture_output=True, text=True, timeout=150)
        return ids, r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        return ids, f'TIMEOUT {e}'


comp, e2e = collect('test_component.py'), collect('test_e2e.py', 'test_bench.py')
alone = [i for i in e2e if 'p1_15' in i]     # 灌送會占滿 CPU，最後單獨執行
shared = [i for i in e2e if i not in alone]
t0, logs, expected = time.time(), {}, {}
with cf.ThreadPoolExecutor(a.jobs) as ex:
    batch = [comp] * (a.repeat if comp else 0) + [[i] for _ in range(a.repeat) for i in shared]
    for ids, log in itertools.chain(ex.map(run, batch), map(run, [[i] for _ in range(a.repeat) for i in alone])):
        for i in ids:
            name = i.split('::')[1]
            expected[name] = expected.get(name, 0) + 1
            logs[name] = log

recs = {}
for line in open(RESULTS) if os.path.exists(RESULTS) else []:
    r = json.loads(line)
    recs.setdefault(r['test'], []).append(r)

table, bad, reproduced = [], [], 0
for name, want in expected.items():
    rs = recs.get(name, [])
    ok = sum(r['outcome'] == 'passed' for r in rs)
    hit = [r for r in rs if r['outcome'] == 'failed' and r['when'] == 'call' and r['exc'] == 'AssertionError']
    other = [r for r in rs if r not in hit and r['outcome'] != 'passed']
    control = name.startswith('test_control_')
    if len(rs) != want or other or (control and hit):
        state = 'HARNESS ERROR' if not (control and hit) else 'CONTROL FAILED'
        bad.append(name)
    elif control:
        state = 'CONTROL PASS'
    else:
        state = 'REPRODUCED' if len(hit) == want else 'NOT REPRODUCED' if ok == want else 'INTERMITTENT'
        reproduced += bool(hit)
    msg = (other or hit or [{'msg': ''}])[0]['msg'].split('\nassert')[0].replace('\n', ' ')
    num = re.search(r'p1_(\d\d)', name).group(1)
    table.append((num, control, name, state, f'{len(hit)}/{want}' if not control else f'{ok}/{want}', msg))

print('| 編號 | 測試 | 結果 | 失敗（發現）或通過（對照）次數 | 首次失敗訊息 |\n|---|---|---|---|---|')
for num, _, name, state, count, msg in sorted(table):
    print(f'| P1-{num} | `{name}` | {state} | {count} | {msg[:260].replace("|", "/")} |')
find = [t for t in table if not t[1]]
print(f'\n發現測試 {len(find)} 個，其中 {reproduced} 個失敗並重現，涵蓋 {len({t[0] for t in find if t[3] == "REPRODUCED"})} 個 P1 編號；'
      f'對照 {len(table) - len(find)} 個；不可採信 {len(bad)} 個；耗時 {time.time() - t0:.0f} s')
for name in bad:
    print(f'\n===== {name} =====\n{logs[name][-3000:]}')
sys.exit(2 if bad or not table else 1 if reproduced else 0)
