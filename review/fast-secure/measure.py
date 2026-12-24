#!/usr/bin/env python3
"""Alternate the existing pipeline and the new channel and record every latency.

Run inside the container, in a built and sourced workspace, with nothing else running:
  measure.py OUTPUT_DIR --rounds 5 --count 10000 --rate 100 --only existing_cpp fast_shm_cpp
The order is reversed every other round. Start and end points are the same in all conditions:
right before the commander's publish call, until the consumer's callback runs.
"""
import argparse
import json
import os
import subprocess
import time
from pathlib import Path

LIB = Path(subprocess.check_output(['ros2', 'pkg', 'prefix', 'ros2_pqc_fast'], text=True).strip()) / 'lib/ros2_pqc_fast'
CPP, PY, SETUP = str(LIB / 'pqcf_bench'), str(LIB / 'pqcf_bench.py'), str(LIB / 'pqc_setup')
LOCAL = '127.0.0.1'
# Set up by wg_setup.sh and tunnels_setup.sh. The two ends then run in their own network namespaces.
TUNNEL, WIRE = '10.99.0.1', '192.0.2.1'          # wireguard-go, no tunnel
KERNEL_WG, IPSEC = '10.98.0.1', '203.0.113.1'  # both in the kernel
CONDITIONS = {
    # name: (program, mode, uses existing signer and verifier, (shared memory, wait), address of the robot)
    'existing_cpp': (CPP, 'topic', True, None, LOCAL),
    'existing_py': (PY, 'topic', True, None, LOCAL),
    'plain_cpp': (CPP, 'topic', False, None, LOCAL),
    'fast_shm_cpp': (CPP, 'fast', False, (True, 'predict'), LOCAL),
    'fast_udp_cpp': (CPP, 'fast', False, (False, 'predict'), LOCAL),
    'fast_shm_py': (PY, 'fast', False, (True, 'predict'), LOCAL),
    'spin_shm_cpp': (CPP, 'fast', False, (True, 'spin'), LOCAL),
    'spin_udp_cpp': (CPP, 'fast', False, (False, 'spin'), LOCAL),
    'wg_existing_cpp': (CPP, 'topic', True, None, TUNNEL),
    'wg_fast_cpp': (CPP, 'fast', False, (False, 'predict'), TUNNEL),
    'ipsec_existing_cpp': (CPP, 'topic', True, None, IPSEC),
    'ipsec_fast_cpp': (CPP, 'fast', False, (False, 'predict'), IPSEC),
    'ipsec_spin_cpp': (CPP, 'fast', False, (False, 'spin'), IPSEC),
    'kwg_fast_cpp': (CPP, 'fast', False, (False, 'predict'), KERNEL_WG),
    'kwg_spin_cpp': (CPP, 'fast', False, (False, 'spin'), KERNEL_WG),
    'wire_fast_cpp': (CPP, 'fast', False, (False, 'predict'), WIRE),
    'wire_spin_cpp': (CPP, 'fast', False, (False, 'spin'), WIRE),
}


def provision(root: Path, shared_memory: bool, wait: str, address: str) -> None:
    def run(who, *args):
        subprocess.run([SETUP, '--dir', str(root / who), *args], check=True, stdout=subprocess.DEVNULL)
    run('robot', 'init', '--source-id', 'robot_1', '--scope', '/robot_1')
    run('robot', 'channel', '/cmd_vel', '--listen', f'{address}:47800')
    run('commander', 'init', '--source-id', 'commander_1', '--scope', '/robot_1')
    run('commander', 'channel', '/cmd_vel', '--to', 'robot_1', '--address', f'{address}:47800')
    run('robot', 'trust', '--source-id', 'commander_1', '--public-key', str(root / 'commander/identity-1.pub'))
    run('commander', 'trust', '--source-id', 'robot_1', '--public-key', str(root / 'robot/identity-1.pub'))
    for who, line, extra in (('robot', f'listen: {address}:47800', f'\n    shared_memory: {str(shared_memory).lower()}'),
                             ('commander', f'address: {address}:47800', '')):
        config = root / who / 'fast.yaml'
        text = config.read_text()
        assert line in text
        config.write_text(text.replace(line, f'{line}{extra}\n    wait: {wait}'))


def reap(process) -> tuple:
    """Exit code and CPU seconds of a child."""
    _, status, usage = os.wait4(process.pid, 0)
    process.returncode = os.waitstatus_to_exitcode(status)
    return process.returncode, round(usage.ru_utime + usage.ru_stime, 2)


def one(name: str, out: Path, args) -> None:
    program, mode, pipeline, variant, address = CONDITIONS[name]
    env = dict(os.environ, LIMIT_S=str(int(args.count / args.rate + 40)))
    env['ROS_LOCALHOST_ONLY'] = '0'  # as before this package was installed
    if mode == 'topic' and not pipeline:
        env.update(SEND_TOPIC='/bench/plain', RECV_TOPIC='/bench/plain')
    commander, robot = [], []
    if address != LOCAL:
        commander, robot = (['ip', 'netns', 'exec', who] for who in ('commander', 'robot'))
        if pipeline:
            profile = Path(__file__).resolve().with_name('dds_tunnel.xml').read_text()
            env['FASTRTPS_DEFAULT_PROFILES_FILE'] = str(args.output / f'dds-{address}.xml')
            (args.output / f'dds-{address}.xml').write_text(profile.replace('10.99.0.', address[:-1]))
    log = open(out.with_suffix('.log'), 'w')
    nodes = []
    if pipeline:
        keys = args.output / 'keys'
        for kind, executable, parameter, where in (
                ('signer', args.signer, f'private_key_path:={keys}/signer/mldsa44_private.key', commander),
                ('verifier', args.verifier, f'trust_store_path:={keys}/trust/trust_store.yaml', robot)):
            prefix = subprocess.check_output(['ros2', 'pkg', 'prefix', f'ros2_pqc_{kind}'], text=True).strip()
            nodes.append(subprocess.Popen(
                [*where, f'{prefix}/lib/ros2_pqc_{kind}/{executable}', '--ros-args', '-p', parameter],
                env=env, stdout=log, stderr=log))
        time.sleep(2)

    def environment(who):
        return dict(env, ROS2_PQC_CONFIG=str(args.output / f'fast-{address}-{variant}' / who / 'fast.yaml'))
    receiver = subprocess.Popen([*robot, program, 'recv', mode, str(args.count), str(out)], env=environment('robot'),
                                stdout=log, stderr=log)
    sender = subprocess.Popen([*commander, program, 'send', mode, str(args.rate), str(args.count)],
                              env=environment('commander'), stdout=log, stderr=log)
    results = [reap(sender), reap(receiver)]
    for node in nodes:
        node.kill()  # N-01: an idle rclpy node may ignore SIGTERM
        results.append(reap(node))
    print(time.strftime('%H:%M:%S'), out.name, 'exit', [r[0] for r in results[:2]], 'load', os.getloadavg()[0],
          'cpu_s sender,receiver,signer,verifier', [r[1] for r in results], flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('output', type=Path)
    parser.add_argument('--rounds', type=int, default=5)
    parser.add_argument('--count', type=int, default=10000)
    parser.add_argument('--rate', type=float, default=100)
    parser.add_argument('--only', nargs='+', default=[n for n, c in CONDITIONS.items() if c[4] == LOCAL], choices=list(CONDITIONS))
    parser.add_argument('--signer', default='signer_node')
    parser.add_argument('--verifier', default='verifier_node')
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True)
    subprocess.run(['ros2', 'run', 'ros2_pqc_crypto', 'pqc_generate_demo_keys', '--keys-dir',
                    str(args.output / 'keys'), '--overwrite'], check=True, stdout=subprocess.DEVNULL)
    for variant, address in {CONDITIONS[name][3:] for name in args.only if CONDITIONS[name][1] == 'fast'}:
        provision(args.output / f'fast-{address}-{variant}', *variant, address)
    (args.output / 'meta.json').write_text(json.dumps(
        {'rounds': args.rounds, 'count': args.count, 'rate': args.rate, 'jitter': os.environ.get('JITTER', '0'),
         'conditions': args.only}))
    for number in range(args.rounds):
        for name in args.only if number % 2 == 0 else reversed(args.only):
            one(name, args.output / f'{name}.{number}.txt', args)


if __name__ == '__main__':
    main()
