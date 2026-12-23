"""T5 突變測試：從 canonical 編碼移除任一欄位，看既有測試能否發現。只改 /tmp 下的複本。"""
import concurrent.futures as cf, os, re, shutil, subprocess
SRC = '/ros2_ws/src/ros2_pqc_crypto'
code = open(f'{SRC}/ros2_pqc_crypto/adapters/twist_adapter.py').read()
lines = code.split('\n')
s = next(i for i, l in enumerate(lines) if 'parts = [' in l); e = next(i for i in range(s, len(lines)) if lines[i].strip() == ']')
muts = [('（控制組：不改）', code)] + [('移除 ' + lines[i].strip(), '\n'.join(lines[:i] + lines[i + 1:])) for i in range(s + 1, e)]
muts.append(('字串不加長度前綴', code.replace("struct.pack('<I', len(encoded)) + encoded", 'encoded')))
muts.append(('改為 big-endian', code.replace("'<", "'>")))


def run(k):
    d = f'/tmp/mut_{os.getpid()}_{k}'
    shutil.copytree(f'{SRC}/ros2_pqc_crypto', f'{d}/ros2_pqc_crypto')
    open(f'{d}/ros2_pqc_crypto/adapters/twist_adapter.py', 'w').write(muts[k][1])
    env = {**os.environ, 'PYTHONPATH': d + ':' + os.environ['PYTHONPATH']}
    w = subprocess.run(['python3', '-c', 'import ros2_pqc_crypto as m; print(m.__file__)'], env=env, cwd=d, capture_output=True, text=True).stdout
    assert w.startswith(d), w
    r = subprocess.run(['python3', '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '--rootdir', d, f'{SRC}/test/test_crypto_core.py'], env=env, cwd=d, capture_output=True, text=True)
    return muts[k][0], r.returncode, r.stdout.strip().split('\n')[-1]


with cf.ThreadPoolExecutor(3) as ex:
    res = list(ex.map(run, range(len(muts))))
for name, rc, tail in res:
    print(f'{"未發現" if rc == 0 else "發現  "} | {name} | {tail}')
print(f'未被既有測試發現的突變: {sum(rc == 0 for _, rc, _ in res[1:])}/{len(res) - 1}')
