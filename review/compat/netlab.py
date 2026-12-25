"""兩台模擬主機（network namespace：station、robot）與各種保護設定。需要 root、/dev/net/tun，並先 source 工作區。

veth 192.0.2.0/24；wireguard-go 隧道 10.99.0.0/24。兩邊的 /dev/shm 分開，所以不可能經共享記憶體通訊。
"""
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

ADDRESS = {'wire': {'station': '192.0.2.1', 'robot': '192.0.2.2'}, 'vpn': {'station': '10.99.0.1', 'robot': '10.99.0.2'}}
CLEAN = {k: v for k, v in os.environ.items() if not k.startswith(('ROS_SECURITY', 'ROS2_PQC', 'RMW_', 'FASTRTPS'))}
CLEAN['ROS_DOMAIN_ID'] = '9'
READY = 'mountpoint -q /dev/shm && mount -t tmpfs -o size=1g tmpfs /dev/shm; exec "$@"'


def sh(command, **kw):
    return subprocess.run(command, shell=isinstance(command, str), check=True, **kw)


def on(host: str) -> list:
    """Prefix of a command that runs on this host, with its own /dev/shm."""
    return ['ip', 'netns', 'exec', host, 'bash', '-c', READY, '-'] if host else []


def up(vpn: bool, netem: str = '') -> list:
    """Creates both hosts. Returns the process ids of the VPN."""
    sh('ip link add l-station type veth peer name l-robot')
    for host in ('station', 'robot'):
        sh(f'ip netns add {host} && ip link set l-{host} netns {host} && ip -n {host} link set l-{host} name eth0 && '
           f'ip -n {host} addr add {ADDRESS["wire"][host]}/24 dev eth0 && ip -n {host} link set eth0 up && ip -n {host} link set lo up && '
           f'ip -n {host} route add default dev eth0')
        if netem:
            sh(f'ip netns exec {host} tc qdisc add dev eth0 root netem {netem}')
    if not vpn:
        return []
    keys = Path(tempfile.mkdtemp())
    os.chmod(keys, 0o700)
    for host in ('station', 'robot'):
        sh(f'umask 077; wg genkey > {keys}/{host}.key; wg pubkey < {keys}/{host}.key > {keys}/{host}.pub; '
           f'ip netns exec {host} wireguard-go wg-{host} > {keys}/{host}.log 2>&1; ip -n {host} addr add {ADDRESS["vpn"][host]}/24 dev wg-{host}')
    for host, peer in (('station', 'robot'), ('robot', 'station')):
        sh(f'ip netns exec {host} wg set wg-{host} private-key {keys}/{host}.key listen-port 51820 peer "$(cat {keys}/{peer}.pub)" '
           f'allowed-ips {ADDRESS["vpn"][peer]}/32 endpoint {ADDRESS["wire"][peer]}:51820 && ip -n {host} link set wg-{host} up')
    sh('ip netns exec station ping -qc 3 -i 0.3 10.99.0.2', stdout=subprocess.DEVNULL)
    return [int(p) for p in subprocess.run(['pgrep', '-x', 'wireguard-go'], capture_output=True, text=True).stdout.split()]


def down():
    subprocess.run('pkill -x wireguard-go; ip netns del station; ip netns del robot', shell=True, stderr=subprocess.DEVNULL)


def settings(root: Path) -> dict:
    return dict(re.findall(r'^export (\w+)="(.*)"$', (root / 'current/env').read_text(), re.M))


def fleet(folder: Path, network: str, command: str = '') -> dict:
    """Environment of each host for: local, local_command, plain, classical, vpn, classical_command, vpn_command."""
    def tool(host, *args, **kw):
        # Address detection needs the namespace, not a private /dev/shm.
        prefix = ['ip', 'netns', 'exec', host] if host else []
        return subprocess.Popen([*prefix, 'pqc_fleet', '--dir', str(folder / (host or 'robot')), *args], env=CLEAN, text=True, **kw)

    extra = ['--command', command] if command else []
    if network == 'plain':
        return {h: {**CLEAN, 'ROS_LOCALHOST_ONLY': '0', 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'} for h in ('station', 'robot')}
    if network == 'plain_local':
        return {'': {**CLEAN, 'ROS_LOCALHOST_ONLY': '1', 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'}}
    if network == 'local':
        if not (folder / 'robot').exists():
            assert tool('', 'secure', '--name', 'robot_1', '--domain', '9', *extra, stdout=subprocess.DEVNULL).wait() == 0
        return {'': {**CLEAN, **settings(folder / 'robot')}}
    at = ADDRESS['vpn' if network == 'vpn' else 'wire']
    if not (folder / 'robot').exists():
        folder.mkdir(parents=True, exist_ok=True)
        assert tool('station', 'secure', '--name', 'station', '--operator', '--domain', '9', '--address', at['station'],
                    '--network', network, stdout=subprocess.DEVNULL).wait() == 0
        invite = tool('station', 'invite', stdout=subprocess.PIPE)
        text = ''
        while not re.search(r'(?:[A-Z2-7]{4}-){3}[A-Z2-7]{4}', text):
            text += invite.stdout.readline()
        code = re.search(r'(?:[A-Z2-7]{4}-){3}[A-Z2-7]{4}', text).group()
        time.sleep(0.5)
        assert tool('robot', 'join', at['station'], code, '--name', 'robot_1', '--address', at['robot'], '--network', network, *extra,
                    stdout=subprocess.DEVNULL).wait() == 0
        assert invite.wait(20) == 0
    return {h: {**CLEAN, **settings(folder / h)} for h in ('station', 'robot')}


def cpu_seconds(pid: int) -> float:
    """CPU time of every thread, in nanosecond resolution (schedstat), for a process that keeps its threads."""
    total = 0
    for task in Path(f'/proc/{pid}/task').iterdir():
        try:
            total += int((task / 'schedstat').read_text().split()[0])
        except (OSError, IndexError):
            pass
    return total / 1e9


def machine_busy() -> tuple:
    """(busy, softirq) seconds of the whole machine since boot."""
    v = [int(x) for x in Path('/proc/stat').read_text().splitlines()[0].split()[1:]]
    tick = os.sysconf('SC_CLK_TCK')
    return (sum(v[:3]) + sum(v[5:8])) / tick, v[6] / tick


def save(path: Path, value):
    path.write_text(json.dumps(value, indent=1))
