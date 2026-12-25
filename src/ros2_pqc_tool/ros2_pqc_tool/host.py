"""What one host keeps: its identity, the present bundle, and the files ROS 2 reads."""
import datetime
import fcntl
import json
import os
import re
import socket
import struct
from pathlib import Path

import yaml
from cryptography import x509
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from ros2_pqc_fast import generate_keys
from ros2_pqc_fast.setup_cli import key_id_of

from .authority import make_csr
from .common import Files, Problem, check_member, private_pem, seal, signer_id, unpack, unseal

STANDARD = Path('/etc/ros2_pqc')
PROFILE = Path('/etc/profile.d/ros2_pqc.sh')
MARK = Path('/var/lib/ros2_pqc/protected')  # kept apart from STANDARD, so that losing that directory is noticed
NETWORKS = ('auto', 'off', 'vpn', 'classical')


def distro() -> str:
    return os.environ.get('ROS_DISTRO', '')


def interfaces() -> dict:
    """IPv4 address -> interface name."""
    out = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for _, name in socket.if_nameindex():
            try:
                raw = fcntl.ioctl(s, 0x8915, struct.pack('256s', name.encode()[:15]))  # SIOCGIFADDR
                out[socket.inet_ntoa(raw[20:24])] = name
            except OSError:
                pass
    return out


def is_vpn(interface: str) -> bool:
    """WireGuard in the kernel, or a TUN device (Tailscale, wireguard-go). Says nothing about its algorithms."""
    base = Path('/sys/class/net') / interface
    try:
        return (base / 'tun_flags').exists() or 'DEVTYPE=wireguard' in (base / 'uevent').read_text()
    except OSError:
        return False


def require():
    """From now on nodes do not start here without protection, even if the configuration is missing."""
    MARK.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    Files.write(MARK, 'ROS 2 nodes on this host must be protected. Remove with "pqc_fleet leave".\n')


class Host:
    def __init__(self, root: Path):
        self.root = root
        if not (root / 'host.json').exists():
            raise Problem('this host is not set up. Use "pqc_fleet secure" for a new fleet or "pqc_fleet join" for an existing one.')
        self.info = json.loads((root / 'host.json').read_text())

    @classmethod
    def create(cls, root: Path, name: str, operator: bool, commands, address: str, network: str, dds_only) -> 'Host':
        if (root / 'host.json').exists() and json.loads((root / 'host.json').read_text())['generation']:
            raise Problem(f'this host is already set up ({root})')
        check_member(name, address, [*commands, *dds_only])
        if network not in NETWORKS:
            raise Problem(f'--network must be one of {", ".join(NETWORKS)}')
        (root / 'keys').mkdir(parents=True, exist_ok=True)
        Files.write(root / 'host.json', json.dumps({
            'name': name, 'operator': operator, 'commands': list(commands), 'address': address, 'network': network,
            'dds_only': list(dds_only), 'fleet_key': None, 'authority': None, 'version': 0, 'generation': 0, 'keys': 0}, indent=1))
        return cls(root)

    def save(self):
        Files.write(self.root / 'host.json', json.dumps(self.info, indent=1))

    # ---- identity ----

    def _keys(self, number: int):
        folder = self.root / 'keys'
        ml_dsa = (folder / f'identity-{number}.key').read_bytes(), (folder / f'identity-{number}.pub').read_bytes()
        return ml_dsa, serialization.load_pem_private_key((folder / f'ed25519-{number}.key').read_bytes(), None, default_backend())

    def request(self) -> str:
        """Make a new set of keys and ask for certificates. Private keys stay in this directory."""
        folder, number = self.root / 'keys', 1
        while (folder / f'identity-{number}.key').exists():
            number += 1
        identity = folder / f'identity-{number}.key'
        generate_keys(str(identity), str(identity.with_suffix('.pub')))
        if Files.owner:
            os.chown(identity, *Files.owner)
        dds = ec.generate_private_key(ec.SECP256R1(), default_backend())
        Files.write(folder / f'dds-{number}.key', private_pem(dds), 0o600)
        Files.write(folder / f'ed25519-{number}.key', private_pem(Ed25519PrivateKey.generate()), 0o600)
        content = {k: self.info[k] for k in ('name', 'operator', 'address', 'commands')}
        content['distro'] = distro()
        content['csr'] = make_csr(self.info['name'], dds)
        return seal('request', content, *self._keys(number))

    def renewal(self) -> str:
        """A request for new keys, signed with the present ones as well."""
        own = self.bundle()['members'][self.info['name']]
        present = self._keys(self.info['keys'])
        return seal('renewal', {'version': own['issued'], 'request': self.request()}, *present)

    def update_request(self, nonce: str) -> str:
        """Asks for the present bundle and proves membership."""
        return seal('update', {'name': self.info['name'], 'nonce': nonce}, *self._keys(self.info['keys']))

    # ---- bundle ----

    def current(self) -> Path:
        return self.root.resolve() / 'current'

    def bundle(self) -> dict:
        return unseal('bundle', (self.current() / 'fleet.bundle').read_text())[0]

    def apply(self, blob: str) -> bool:
        """Check a bundle and start using it. Returns False if it is the one in use."""
        bundle, keys = unseal('bundle', blob)
        if self.info['fleet_key'] is None:
            raise Problem('the key of the fleet authority is not known yet')
        if signer_id(keys) != self.info['fleet_key']:
            raise Problem('this bundle was not signed by the authority of our fleet')
        if bundle['version'] < self.info['version']:
            raise Problem(f"this bundle is older (version {bundle['version']}) than the one in use ({self.info['version']})")
        if self.info['name'] not in bundle['members']:
            raise Problem(f"{self.info['name']} is not a member of this fleet any more")
        if bundle['version'] == self.info['version']:
            return False
        self.install(blob, bundle)
        return True

    def refresh(self):
        """Write the files again after a change of the local settings."""
        blob = (self.current() / 'fleet.bundle').read_text()
        self.install(blob, unseal('bundle', blob)[0])

    def network_mode(self) -> str:
        """off: DDS stays on this host. vpn, classical: DDS uses only the given address."""
        wanted, address = self.info['network'], self.info['address']
        if wanted == 'off' or (wanted == 'auto' and not address):
            return 'off'
        if wanted == 'classical':
            return 'classical'
        interface = interfaces().get(address)
        if interface and is_vpn(interface):
            return 'vpn'
        if wanted == 'vpn':
            raise Problem(f'{address} is not the address of a VPN interface on this host')
        return 'off'

    def install(self, blob: str, bundle: dict):
        name, members = self.info['name'], bundle['members']
        own = members[name]
        mine = unpack(own['keys'][0])
        pub = next((p for p in (self.root / 'keys').glob('identity-*.pub') if p.read_bytes() == mine), None)
        if not pub:
            raise Problem('the bundle names a key that this host does not have')
        number = int(pub.stem.split('-')[1])
        network = self.network_mode()
        commands_used = any(m['commands'] for m in ([own] if not own['operator'] else members.values()))

        generation = self.info['generation'] + 1
        while (self.root / 'versions' / str(generation)).exists():
            generation += 1
        target = self.root / 'versions' / str(generation)
        enclave = target / 'keystore' / 'enclaves' / name
        enclave.mkdir(parents=True)
        Files.write(target / 'fleet.bundle', blob)
        for file, content in (('identity_ca.cert.pem', bundle['dds_ca']), ('permissions_ca.cert.pem', bundle['dds_ca']),
                              ('cert.pem', own['certificate']), ('governance.p7s', bundle['dds_governance']),
                              ('permissions.p7s', own['permissions']), ('crl.pem', bundle['dds_crl'])):
            Files.write(enclave / file, content)
        Files.write(enclave / 'key.pem', (self.root / f'keys/dds-{number}.key').read_bytes(), 0o600, for_nodes=True)

        env = {'ROS_SECURITY_ENABLE': 'true', 'ROS_SECURITY_STRATEGY': 'Enforce',
               'ROS_SECURITY_KEYSTORE': self.current() / 'keystore', 'ROS_SECURITY_ENCLAVE_OVERRIDE': f'/{name}',
               'ROS_DOMAIN_ID': bundle['domain'], 'RMW_IMPLEMENTATION': 'rmw_pqc_cpp' if commands_used else 'rmw_fastrtps_cpp',
               'ROS2_PQC_CONFIG': self.current() / 'fast.yaml', **reach(network == 'off'),
               # Holds if a setup file resets the variables above. Fast DDS 3 warns about the old name.
               ('FASTRTPS' if distro() in ('humble', 'jazzy') else 'FASTDDS') + '_DEFAULT_PROFILES_FILE': self.current() / 'dds.xml'}
        peers = [m['address'] for n, m in members.items() if n != name and m['address']]
        Files.write(target / 'dds.xml', dds_profile([] if network == 'off' else [self.info['address']],
                                                    [] if network == 'off' else peers))
        Files.write(target / 'env', ''.join(f'export {k}="{v}"\n' for k, v in env.items()))
        self._command_channel(target, bundle, number, network)

        if self.root == STANDARD:
            require()
        # Everything changes at once. Running nodes read trust_store.yaml through this link.
        link = self.root / f'.current-{os.getpid()}'
        os.symlink(Path('versions') / str(generation), link)
        os.replace(link, self.root / 'current')
        self.info.update(version=bundle['version'], generation=generation, keys=number)
        self.save()

    def _command_channel(self, target: Path, bundle: dict, number: int, network: str):
        """Configuration of ros2_pqc_fast for topics whose every message needs a signature."""
        name, members = self.info['name'], bundle['members']
        own, trusted, channels = members[name], [], {}
        device = {'off': 'lo', 'vpn': interfaces().get(self.info['address'])}.get(network)
        for peer, member in members.items():
            # Robots do not take commands from each other, nor operators from operators.
            if peer != name and own['operator'] == member['operator']:
                continue
            for raw in map(unpack, member['keys']):
                Files.write(target / f'{key_id_of(raw)}.pub', raw)
                trusted.append({'source_id': peer, 'key_id': key_id_of(raw), 'sig_scheme': 'ML_DSA_44',
                                'public_key_path': f'{key_id_of(raw)}.pub', 'enabled': True})
        for peer, member in members.items():
            for topic, port in member['commands'].items():
                if peer == name:  # the publisher may run on this robot too, for example navigation
                    channels[topic] = {'listen': f'{"127.0.0.1" if network == "off" else "0.0.0.0"}:{port}', 'receiver_id': name, 'address': f'127.0.0.1:{port}'}
                elif own['operator'] and member['address']:
                    channels[topic] = {'receiver_id': peer, 'address': f"{member['address']}:{port}"}
                    if device:
                        channels[topic]['interface'] = device
        key = self.root.resolve() / f'keys/identity-{number}.key'
        Files.write(target / 'trust_store.yaml', yaml.safe_dump({'trusted_keys': trusted}, sort_keys=False))
        Files.write(target / 'policy.yaml', yaml.safe_dump({'dds_only': self.info['dds_only']}))
        Files.write(target / 'fast.yaml', yaml.safe_dump({
            'identity': {'source_id': name, 'key_id': key_id_of(unpack(own['keys'][0])), 'private_key': str(key)},
            'trust_store': 'trust_store.yaml', 'scope': bundle['fleet'], 'channels': channels}, sort_keys=False))

    def environment(self) -> dict:
        return dict(re.findall(r'^export (\w+)="(.*)"$', (self.current() / 'env').read_text(), re.M))

    def cut_off(self) -> list:
        """Members whose DDS Security does not work with ours. Fast DDS 2.6 (Humble) names the algorithm of the fleet's
        certificates "ECDSA-SHA256" and later ones "EC-prime256v1", and each refuses a name that is not its own."""
        members = self.bundle()['members']
        own = members[self.info['name']].get('distro')
        return [n for n, m in members.items() if own and m.get('distro') and (m['distro'] == 'humble') != (own == 'humble')]

    def certificate_end(self) -> datetime.datetime:
        own = self.bundle()['members'][self.info['name']]
        return x509.load_pem_x509_certificate(own['certificate'].encode(), default_backend()).not_valid_after

    def profile(self) -> str:
        """Make login shells use the protection. Only for the standard location."""
        if os.geteuid() == 0 and self.root == STANDARD and PROFILE.parent.is_dir():
            Files.write(PROFILE, f'[ -r {self.current()}/env ] && . {self.current()}/env\n')
        return f'. {self.current()}/env'


def leave(root: Path):
    """Give up the protection. Returns the new place of the configuration, which is kept, or None if there was none."""
    kept = None
    if root.exists():
        kept = root.with_name(f'{root.name}.left-{datetime.datetime.now(datetime.timezone.utc):%Y%m%dT%H%M%SZ}')
        root.rename(kept)
    if root == STANDARD:
        PROFILE.unlink(missing_ok=True)
        MARK.unlink(missing_ok=True)  # last: nodes refuse to start until here
    return kept


def reach(local: bool) -> dict:
    """How far discovery goes. Later distributions warn about the variable of Humble, whatever its value."""
    if distro() == 'humble':
        return {'ROS_LOCALHOST_ONLY': int(local)}
    return {'ROS_AUTOMATIC_DISCOVERY_RANGE': 'LOCALHOST' if local else 'SUBNET'}


def dds_profile(addresses, peers) -> str:
    """Only shared memory, the loopback device and the given addresses. Members are contacted directly, since
    VPNs usually do not carry the multicast that DDS discovery relies on."""
    locators = ''.join(f'<locator><udpv4><address>{p}</address></udpv4></locator>' for p in ['127.0.0.1', *sorted(set(peers))])
    allowed = ''.join(f'<address>{a}</address>' for a in ['127.0.0.1', *addresses])
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<profiles xmlns="http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles">
<transport_descriptors>
<transport_descriptor><transport_id>shm</transport_id><type>SHM</type></transport_descriptor>
<transport_descriptor><transport_id>udp</transport_id><type>UDPv4</type><maxInitialPeersRange>32</maxInitialPeersRange>
<interfaceWhiteList>{allowed}</interfaceWhiteList></transport_descriptor>
</transport_descriptors>
<participant profile_name="ros2_pqc" is_default_profile="true"><rtps>
<userTransports><transport_id>shm</transport_id><transport_id>udp</transport_id></userTransports>
<useBuiltinTransports>false</useBuiltinTransports>
<builtin><initialPeersList><locator><udpv4><address>239.255.0.1</address></udpv4></locator>{locators}</initialPeersList></builtin>
</rtps></participant>
</profiles>
'''
