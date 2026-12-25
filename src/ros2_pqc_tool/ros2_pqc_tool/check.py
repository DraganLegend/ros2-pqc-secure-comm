"""Finds ROS 2 communication on this host that is not protected, and says how to fix it."""
import datetime
import os
import subprocess
import sys
from pathlib import Path

from .common import Problem
from .host import reach

SECURITY = ('ROS_SECURITY_ENABLE', 'ROS_SECURITY_STRATEGY', 'ROS_SECURITY_KEYSTORE')
LISTENER = '''
import time, rclpy
context = rclpy.Context(); rclpy.init(context=context)
node = rclpy.create_node("pqc_fleet_check", context=context, enable_rosout=False, start_parameter_services=False)
end = time.monotonic() + 3
while time.monotonic() < end: time.sleep(0.2)
for name, space in node.get_node_names_and_namespaces():
    if name != "pqc_fleet_check": print("node " + space.rstrip("/") + "/" + name)
'''


def ros_processes():
    """(pid, command, environment, reason it cannot be read) of every process that has a ROS middleware loaded."""
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            command = (entry / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace').strip()
            maps = (entry / 'maps').read_text(errors='replace')
        except PermissionError:
            yield int(entry.name), command, None
            continue
        except OSError:
            continue
        if not any(library in maps for library in ('/librmw_', '/libfastrtps', '/libddsc', '/libnddsc')):
            continue
        try:
            raw = (entry / 'environ').read_bytes()
        except OSError:
            yield int(entry.name), command, None
            continue
        yield int(entry.name), command, dict(item.split('=', 1) for item in raw.decode(errors='replace').split('\0') if '=' in item)


def unprotected(environment: dict) -> str:
    if environment.get('ROS_SECURITY_ENABLE') != 'true':
        return 'ROS_SECURITY_ENABLE is not "true", so it talks in plain text'
    if environment.get('ROS_SECURITY_STRATEGY') != 'Enforce':
        return 'ROS_SECURITY_STRATEGY is not "Enforce", so it may fall back to plain text'
    return ''


def listen_in_plain_text(environment: dict) -> list:
    """Names of the nodes that an outsider without any key can see, from this host and from the network."""
    skip = (*SECURITY, 'ROS_SECURITY_ENCLAVE_OVERRIDE', 'FASTRTPS_DEFAULT_PROFILES_FILE', 'FASTDDS_DEFAULT_PROFILES_FILE')
    plain = {k: v for k, v in environment.items() if k not in skip}
    running = [subprocess.Popen([sys.executable, '-c', LISTENER], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env={**plain, 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp', **{k: str(v) for k, v in reach(local).items()}})
               for local in (False, True)]
    names = set()
    for process in running:
        out, error = process.communicate(timeout=30)
        if process.returncode:
            raise Problem('could not listen on the network: ' + (error.strip().splitlines() or ['no reason given'])[-1])
        names.update(line[5:] for line in out.splitlines() if line.startswith('node '))
    return sorted(names)


def run(host, say=print) -> int:
    """Returns the number of problems. host is None if this host is not set up."""
    problems = 0

    def bad(text, fix):
        nonlocal problems
        problems += 1
        say(f'NOT PROTECTED  {text}\n               fix: {fix}')

    environment = host.environment() if host else {}
    source = f'. {host.current()}/env' if host else ''
    if not host:
        bad('this host is not set up', 'pqc_fleet secure for a new fleet, or pqc_fleet join for an existing one; then restart the nodes')
    for pid, command, env in ros_processes():
        if env is None:
            if 'ros' in command:
                say(f'UNKNOWN        process {pid} ({command[:70]}): run this check with sudo to see it')
                problems += 1
            continue
        reason = unprotected(env)
        if reason:
            daemon = 'ros2cli.daemon' in command
            bad(f'process {pid} ({command[:70]}): {reason}', 'ros2 daemon stop' if daemon else
                f'stop it, run "{source}" in its shell or service, and start it again' if host else 'as above')
        elif host and env.get('ROS_SECURITY_KEYSTORE') != environment['ROS_SECURITY_KEYSTORE']:
            say(f'OTHER FLEET    process {pid} ({command[:70]}) uses keystore {env.get("ROS_SECURITY_KEYSTORE")}')
        else:
            say(f'ok             process {pid} ({command[:70]})')

    reason = unprotected(dict(os.environ))
    if reason and host:
        bad(f'this shell: {reason}', source)
    for name in listen_in_plain_text({**os.environ, **environment}):
        bad(f'node {name} is visible without any key', 'find its host and set it up with "pqc_fleet join"')
    if not host:
        return problems

    for name in host.cut_off():
        say(f'NO CONNECTION  {name} runs another ROS 2 distribution: only signed command topics work between Humble and later ones')
    end = host.certificate_end()
    left = (end - datetime.datetime.utcnow()).days
    if left < 30:
        bad(f'the certificate of this host {"has expired" if left < 0 else f"expires in {left} days"} ({end})',
            'pqc_fleet renew, then restart the nodes')
    coverage(host, environment, say)
    say('no unprotected ROS 2 communication found' if not problems else f'{problems} problem(s) found')
    return problems


def coverage(host, environment, say):
    own = host.bundle()['members'][host.info['name']]
    say(f"\nhost {host.info['name']}, fleet version {host.info['version']}, certificate valid until {host.certificate_end()}")
    say('traffic                        protection                                    post-quantum')
    say('all topics, services, actions  DDS Security: ECDSA P-256, AES-GCM            no')
    if environment['RMW_IMPLEMENTATION'] == 'rmw_pqc_cpp':
        say('command topics                 signed per command: ML-DSA-44, ML-KEM-768     yes')
    network = host.network_mode()
    say({'off': 'between hosts                  DDS stays on this host                        -',
         'vpn': 'between hosts                  VPN on ' + f"{host.info['address']:<38} depends on the VPN: check its key exchange",
         'classical': 'between hosts                  DDS Security only (--network classical)        no: can be recorded now and decrypted later',
         }[network])
    for topic in own['commands']:
        say(f'command topic of this host: {topic}')
