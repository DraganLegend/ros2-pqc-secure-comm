"""Finds ROS 2 communication on this host that is not protected, and says how to fix it."""
import datetime
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .common import Problem, printable
from .host import EVIDENCE_MB

SECURITY = ('ROS_SECURITY_ENABLE', 'ROS_SECURITY_STRATEGY', 'ROS_SECURITY_KEYSTORE')
SHELL = (*SECURITY, 'ROS_SECURITY_ENCLAVE_OVERRIDE', 'FASTRTPS_DEFAULT_PROFILES_FILE', 'RMW_IMPLEMENTATION', 'ROS_LOCALHOST_ONLY')
# Middlewares that apply the settings of SROS2. Others, for example rmw_zenoh_cpp, may ignore them.
KNOWN = {'rmw_pqc_cpp', 'rmw_fastrtps_cpp', 'rmw_fastrtps_dynamic_cpp', 'rmw_cyclonedds_cpp', 'rmw_connextdds'}
HELPERS = re.compile(r'rmw_implementation|rmw_dds_common.*|rmw_fastrtps_shared_cpp|rmw_connextdds_common')
LISTENER = '''
import time, rclpy
context = rclpy.Context(); rclpy.init(context=context)
node = rclpy.create_node("pqc_fleet_check", context=context, enable_rosout=False, start_parameter_services=False)
end = time.monotonic() + 3
while time.monotonic() < end: time.sleep(0.2)
for name, space in node.get_node_names_and_namespaces():
    if name != "pqc_fleet_check": print("node " + space.rstrip("/") + "/" + name)
'''


def middlewares(maps: str) -> set:
    return {name for name in re.findall(r'/lib(rmw_\w+)\.so', maps) if not HELPERS.fullmatch(name)}


def ros_processes():
    """(pid, command, environment, names of the middlewares) of every process that has loaded one. The environment is
    None if this user may not look at the process."""
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            command = printable((entry / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace').strip())
            maps = (entry / 'maps').read_text(errors='replace')
        except PermissionError:
            if command:  # not a thread of the kernel
                yield int(entry.name), command, None, set()
            continue
        except OSError:
            continue
        if not any(library in maps for library in ('/librmw_', '/libfastrtps', '/libddsc', '/libnddsc')):
            continue
        try:
            raw = (entry / 'environ').read_bytes()
        except OSError:
            yield int(entry.name), command, None, set()
            continue
        yield (int(entry.name), command, dict(item.split('=', 1) for item in raw.decode(errors='replace').split('\0') if '=' in item),
               middlewares(maps))


def unprotected(environment: dict) -> str:
    if environment.get('ROS_SECURITY_ENABLE') != 'true':
        return 'ROS_SECURITY_ENABLE is not "true", so it talks in plain text'
    if environment.get('ROS_SECURITY_STRATEGY') != 'Enforce':
        return 'ROS_SECURITY_STRATEGY is not "Enforce", so it may fall back to plain text'
    return ''


def listen_in_plain_text(environment: dict) -> list:
    """Names of the nodes that an outsider without any key can see, from this host and from the network."""
    skip = (*SECURITY, 'ROS_SECURITY_ENCLAVE_OVERRIDE', 'FASTRTPS_DEFAULT_PROFILES_FILE')
    plain = {k: v for k, v in environment.items() if k not in skip}
    running = [subprocess.Popen([sys.executable, '-c', LISTENER], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env={**plain, 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp', 'ROS_LOCALHOST_ONLY': local})
               for local in '01']
    names = set()
    for process in running:
        out, error = process.communicate(timeout=30)
        if process.returncode:
            raise Problem('could not listen on the network: ' + (error.strip().splitlines() or ['no reason given'])[-1])
        names.update(printable(line[5:]) for line in out.splitlines() if line.startswith('node '))
    return sorted(names)


def run(host, say=print) -> int:
    """Returns 0 if everything is protected, 1 if something is not, 2 if this cannot be told."""
    problems, unseen, unclear = 0, [], 0

    def bad(text, fix):
        nonlocal problems
        problems += 1
        say(f'NOT PROTECTED  {text}\n               fix: {fix}')

    environment = host.environment()
    source = f'. {host.current()}/env'
    for pid, command, env, loaded in ros_processes():
        if env is None:
            unseen.append(f'{pid} ({command[:40]})')
            continue
        reason = unprotected(env)
        if reason:
            daemon = 'ros2cli.daemon' in command
            bad(f'process {pid} ({command[:70]}): {reason}', 'ros2 daemon stop' if daemon else
                f'stop it, run "{source}" in its shell or service, and start it again')
        elif env.get('ROS_SECURITY_KEYSTORE') != environment['ROS_SECURITY_KEYSTORE']:
            say(f'OTHER FLEET    process {pid} ({command[:70]}) uses keystore '
                f'{printable(env.get("ROS_SECURITY_KEYSTORE", "(none)"))}, '
                'which this check does not know')
            unclear += 1
        elif not loaded or environment['RMW_IMPLEMENTATION'] != 'rmw_pqc_cpp' and not loaded <= KNOWN:
            say(f'NOT CHECKED    process {pid} ({command[:70]}) uses {", ".join(sorted(loaded)) or "DDS without ROS 2"}, '
                'which may ignore the security settings')
            unclear += 1
        elif environment['RMW_IMPLEMENTATION'] == 'rmw_pqc_cpp' and 'rmw_pqc_cpp' not in loaded:
            bad(f'process {pid} ({command[:70]}): it uses {", ".join(sorted(loaded))}, so it takes and sends commands without '
                'a signature per command', f'stop it, run "{source}" in its shell or service, and start it again')
        else:
            say(f'ok             process {pid} ({command[:70]})')

    reason = unprotected(dict(os.environ))
    if reason:
        bad(f'this shell: {reason}', source)
    for name in listen_in_plain_text({**os.environ, **environment}):
        bad(f'node {name} is visible without any key', 'find its host and set it up with "pqc_fleet join"')

    end = host.certificate_end()
    left = (end - datetime.datetime.utcnow()).days
    if left < 30:
        bad(f'the certificate of this host {"has expired" if left < 0 else f"expires in {left} days"} ({end})',
            'pqc_fleet renew, then restart the nodes')
    coverage(host, environment, say)
    if unseen:
        say(f'NOT CHECKED    {len(unseen)} processes of other users, for example {unseen[0]}. Run "pqc_fleet check --root" to see them')
    if problems:
        say(f'{problems} problem(s) found')
    elif unseen or unclear:
        say('nothing unprotected found, but NOT EVERYTHING COULD BE CHECKED (see above)')
    else:
        say('no unprotected ROS 2 communication found')
    return 1 if problems else 2 if unseen or unclear else 0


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
    members, now = host.bundle()['members'], time.time()
    for name, member in members.items():
        for topic in member['commands']:
            if name == host.info['name']:
                say(f'command topic of this host: {topic}')
            elif own['operator']:
                say(f'commands on {topic} go only to {name}')
        if len(member['keys']) > 1 and member.get('previous_until', 0) > now:
            say(f'the previous key of {name} is accepted until {time.strftime("%H:%M", time.localtime(member["previous_until"]))}')
    if own['commands']:
        space = host.info.get('evidence_mb', EVIDENCE_MB)
        say(f'evidence of accepted commands: {host.evidence()}, up to {space} MB per topic; read it with "pqc_fleet evidence"'
            if space else 'evidence of accepted commands: none is kept (--evidence-mb 0)')
        low_space(host, say)


def low_space(host, say):
    topics = len(host.bundle()['members'][host.info['name']]['commands'])
    limit = host.info.get('evidence_mb', EVIDENCE_MB) * topics
    if not limit or not host.evidence().is_dir():
        return
    free = shutil.disk_usage(host.evidence()).free // 1_000_000
    try:
        used = sum(file.stat().st_size for file in host.evidence().iterdir()) // 1_000_000
    except OSError:  # of another user
        used = 0
    if free + used < limit:
        say(f'LOW DISK SPACE {free} MB are free, but the evidence of commands may take {limit - used} MB more. When the disk is full, '
            'this host accepts no commands. Free some space, or set the host up with a smaller --evidence-mb')
