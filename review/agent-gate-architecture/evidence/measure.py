"""Time per signature and bytes per log line. Runs on whatever machine you start it on; a cloud VM with Python is not a robot."""
import json
import os
import platform
import statistics
import subprocess
import time
import zlib
from datetime import datetime, timezone

import cryptography
from cryptography.hazmat.backends.openssl import backend

from spec import SUITES, Audit, Key, KeyList, sign, strict, verify
from test_spec import LEVELS, World

REPEAT = 500
PAYLOAD = b'x' * 1024


def machine():
    with open('/proc/cpuinfo') as info:
        cpu = next(line.split(':')[1].strip() for line in info if line.startswith('model name'))
    virtual = subprocess.run(['systemd-detect-virt'], capture_output=True, text=True).stdout.strip() \
        if os.path.exists('/usr/bin/systemd-detect-virt') else 'not asked'
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. Cloud VM (virtualisation: {virtual}), Python: not a robot, not C++.")
    print(f'{cpu}, {os.cpu_count()} CPUs, load {os.getloadavg()[0]:.1f} at the start, Linux {platform.release()}')
    print(f'Python {platform.python_version()}, cryptography {cryptography.__version__}, {backend.openssl_version_text()}')


def timed(work):
    times = []
    for _ in range(REPEAT):
        began = time.perf_counter_ns()
        work()
        times.append((time.perf_counter_ns() - began) / 1e6)
    return f'{statistics.median(times):7.3f} {statistics.quantiles(times, n=20)[18]:7.3f}'


def speed():
    print(f'\nOne envelope with {len(PAYLOAD)} bytes of payload, {REPEAT} times, milliseconds, JSON and base64 included')
    print(f"{'suite':28}{'sign: median, p95':>18}{'verify: median, p95':>22}{'raw signature':>15}{'envelope':>10}{'public key':>12}")
    for number, suite in SUITES.items():
        key = Key('approver', number)
        keys = KeyList(1, LEVELS, [key.record()])
        envelope = sign(key, 'approver', 'approval', PAYLOAD)
        raw = sum(len(part.sign(b'x')) for part in key.parts)
        signing = timed(lambda: sign(key, 'approver', 'approval', PAYLOAD))
        checking = timed(lambda: verify(keys, envelope, 'approver', 'approval'))
        print(f"{number:>2} {suite.name:25}{signing:>18}{checking:>22}{raw:>15}{len(envelope):>10}{sum(map(len, key.publics)):>12}")


def sizes(suite, approver_suite):
    world = World(suite, approver_suite)
    opened = len(world.log.lines)
    world.action()
    action = world.log.lines[opened:]
    point = world.countersign()
    text = world.log.text()
    print(f'\nBytes per line, gate and agent {SUITES[suite].name}, approver {SUITES[approver_suite].name}')
    for line in world.log.lines:
        inner = json.loads(json.loads(line)['payload'])
        carried = f"  (of these {len(inner['signed'])} the envelope of the {strict(inner['signed'])['role']})" if 'signed' in inner else ''
        print(f"  {json.loads(line)['kind']:<11}{len(line) + 1:>7}{carried}")
    total = sum(len(line) + 1 for line in action)
    print(f'  one approved action = {len(action)} lines, {total} bytes ({len(zlib.compress(chr(10).join(action).encode()))} with zlib)')
    print(f'  countersigned checkpoint of the witness: {len(point)}')
    began = time.perf_counter()
    audit = Audit(text, world.authority.record(), point)
    print(f'  audit of these {len(world.log.lines)} lines: {(time.perf_counter() - began) * 1000:.1f} ms, problems: {audit.problems}')


if __name__ == '__main__':
    start = time.monotonic()
    machine()
    speed()
    for pair in ((1, 16), (1, 1), (2, 2), (3, 3)):
        sizes(*pair)
    print(f'\ntook {time.monotonic() - start:.0f} s')
