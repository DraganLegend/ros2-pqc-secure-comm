"""The authority of a fleet: admits and removes members, and signs the one file that describes the fleet."""
import datetime
import fcntl
import functools
import itertools
import json
import os
import subprocess
import time
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ros2_pqc_fast import generate_keys

from .common import NAME, Files, Problem, check_member, pack, private_pem, proof_of, raw_public, seal, signer_id, unseal

FIRST_PORT = 47800
OVERLAP = 3600  # seconds for which the others accept the previous key of a member, while its nodes are restarted
COMMON_NAME = x509.oid.NameOID.COMMON_NAME

# Same protection as the default of "ros2 security create_keystore".
GOVERNANCE = '''<?xml version="1.0" encoding="UTF-8"?>
<dds><domain_access_rules><domain_rule>
<domains><id>{domain}</id></domains>
<allow_unauthenticated_participants>false</allow_unauthenticated_participants>
<enable_join_access_control>true</enable_join_access_control>
<discovery_protection_kind>ENCRYPT</discovery_protection_kind>
<liveliness_protection_kind>ENCRYPT</liveliness_protection_kind>
<rtps_protection_kind>SIGN</rtps_protection_kind>
<topic_access_rules><topic_rule>
<topic_expression>*</topic_expression>
<enable_discovery_protection>true</enable_discovery_protection>
<enable_liveliness_protection>true</enable_liveliness_protection>
<enable_read_access_control>true</enable_read_access_control>
<enable_write_access_control>true</enable_write_access_control>
<metadata_protection_kind>ENCRYPT</metadata_protection_kind>
<data_protection_kind>ENCRYPT</data_protection_kind>
</topic_rule></topic_access_rules>
</domain_rule></domain_access_rules></dds>
'''
PERMISSIONS = '''<?xml version="1.0" encoding="UTF-8"?>
<dds><permissions><grant name="/{name}">
<subject_name>CN=/{name}</subject_name>
<validity><not_before>{start}</not_before><not_after>{end}</not_after></validity>
<allow_rule><domains><id>{domain}</id></domains>
<publish><topics><topic>*</topic></topics></publish>
<subscribe><topics><topic>*</topic></topics></subscribe>
</allow_rule>
<default>DENY</default>
</grant></permissions></dds>
'''


def x509_name(text: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(COMMON_NAME, text)])


def validity(days: int):
    now = datetime.datetime.utcnow().replace(microsecond=0)
    return now - datetime.timedelta(days=1), now + datetime.timedelta(days=days)


def pem(item) -> str:
    return item.public_bytes(serialization.Encoding.PEM).decode()


def make_csr(name: str, key) -> str:
    return pem(x509.CertificateSigningRequestBuilder().subject_name(x509_name(f'/{name}'))
               .sign(key, hashes.SHA256(), default_backend()))


def alone(change):
    """Runs a change on the present state, one process at a time. "serve" keeps running while "revoke" is used, and
    must not write the state back that it read before."""
    @functools.wraps(change)
    def wrapper(self, *args):
        directory = os.open(self.root, os.O_RDONLY)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            self.load()
            return change(self, *args)
        finally:
            os.close(directory)
    return wrapper


class Authority:
    def __init__(self, root: Path):
        self.root = root
        if not (root / 'fleet.json').exists():
            raise Problem(f'the fleet authority is not on this host ({root}). Run this where "pqc_fleet secure" was used.')
        self.load()

    def load(self):
        self.state = json.loads((self.root / 'fleet.json').read_text())

    @classmethod
    def create(cls, root: Path, fleet: str, domain: int, days: int) -> 'Authority':
        if (root / 'fleet.json').exists():
            raise Problem(f'{root} already holds a fleet')
        if not NAME.fullmatch(fleet):
            raise Problem('the fleet name must start with a lower-case letter and contain only a-z, 0-9 and _')
        if not 0 <= domain <= 101:
            raise Problem('the domain must be between 0 and 101')
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        generate_keys(str(root / 'root-ml-dsa.key'), str(root / 'root-ml-dsa.pub'))
        Files.write(root / 'root-ed25519.key', private_pem(Ed25519PrivateKey.generate()), 0o600)
        key = ec.generate_private_key(ec.SECP256R1(), default_backend())
        name = x509_name(f'{fleet} CA')
        start, end = validity(3650)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(start).not_valid_after(end)
                .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
                .sign(key, hashes.SHA256(), default_backend()))
        Files.write(root / 'dds-ca.key', private_pem(key), 0o600)
        Files.write(root / 'dds-ca.pem', pem(cert))
        state = {'fleet': fleet, 'domain': domain, 'days': days, 'version': 0, 'members': {}, 'revoked': []}
        Files.write(root / 'fleet.json', json.dumps(state, indent=1), 0o600)
        return cls(root)

    def _root_keys(self):
        ed25519 = serialization.load_pem_private_key((self.root / 'root-ed25519.key').read_bytes(), None, default_backend())
        return ((self.root / 'root-ml-dsa.key').read_bytes(), (self.root / 'root-ml-dsa.pub').read_bytes()), ed25519

    def fingerprint(self) -> str:
        ml_dsa, ed25519 = self._root_keys()
        return signer_id((ml_dsa[1], raw_public(ed25519.public_key())))

    def _ca(self):
        return (x509.load_pem_x509_certificate((self.root / 'dds-ca.pem').read_bytes(), default_backend()),
                serialization.load_pem_private_key((self.root / 'dds-ca.key').read_bytes(), None, default_backend()))

    def _smime(self, content: str) -> str:
        return subprocess.run(
            ['openssl', 'smime', '-sign', '-text', '-signer', self.root / 'dds-ca.pem', '-inkey', self.root / 'dds-ca.key'],
            input=content.encode(), stdout=subprocess.PIPE, check=True).stdout.decode()

    @alone
    def admit(self, blob: str, operator: bool) -> str:
        """Add the member that signed this request. The caller has authenticated it (pairing code).
        Robots obey operators, so whoever invites decides whether the new member may be one."""
        request, keys = unseal('request', blob)
        if request.get('operator') and not operator:
            raise Problem('this invitation is for a robot. For an operator station use "pqc_fleet invite --operator".')
        if request.get('name') in self.state['members']:
            raise Problem(f"{request['name']} is already a member. Choose another name, or \"pqc_fleet revoke\" it first.")
        return self._issue(request, keys, None)

    @alone
    def renew(self, blob: str) -> str:
        """New keys for a member. The new request is wrapped in a signature of the member's present key."""
        outer, old_keys = unseal('renewal', blob)
        request, keys = unseal('request', outer['request'])
        member = self.state['members'].get(request['name'])
        if not member or member['signer'] != signer_id(old_keys):
            raise Problem('the renewal is not signed by the present key of a member')
        if outer['version'] != member['issued']:
            raise Problem('the renewal was made for older keys; run "pqc_fleet update" and try again')
        if request['operator'] != member['operator']:
            raise Problem('a renewal cannot turn a robot into an operator station')
        # Operators send a command topic only to the robot that has it. Whoever could take a topic such as /e_stop
        # would keep it from all the others.
        for topic in request['commands']:
            if topic not in member['commands'] and topic not in member.get('allowed', []):
                raise Problem(f"{request['name']} may not take the command topic {topic} by itself. On the host that holds the "
                              f"authority, run \"pqc_fleet allow {request['name']} {topic}\", then try again.")
        return self._issue(request, keys, member, 0 if outer.get('revoke_old') is True else time.time() + OVERLAP)

    @alone
    def allow(self, name: str, topics):
        """Lets a member take command topics with its next renewals."""
        if name not in self.state['members']:
            raise Problem(f'{name} is not a member')
        member = self.state['members'][name]
        check_member(name, '', topics)
        member['allowed'] = sorted({*member.get('allowed', []), *topics})
        Files.write(self.root / 'fleet.json', json.dumps(self.state, indent=1), 0o600)

    @alone
    def member_nonce(self, blob: str) -> str:
        """The nonce that a member signed to get the bundle. The previous key counts too, because the answer to a
        renewal may have been lost, and the host then needs the bundle to start using its new keys."""
        request, keys = unseal('update', blob)
        member = self.state['members'].get(request['name'])
        if not member or signer_id(keys) != member['signer'] and not (
                signer_id(keys) == member.get('previous') and time.time() < member.get('renewed', 0) + OVERLAP):
            raise Problem('only members of the fleet get the list of members')
        return request['nonce']

    def prove(self, request: str, blob: str) -> str:
        """Shows the member that made this request that the bundle is the present one and not a recording."""
        return seal('proof', proof_of(request, blob), *self._root_keys())

    def _issue(self, request: dict, keys, old, previous_until: float = 0) -> str:
        name, address, commands = request['name'], request['address'], request['commands']
        check_member(name, address, commands)
        csr = x509.load_pem_x509_csr(request['csr'].encode(), default_backend())
        if not csr.is_signature_valid or not isinstance(csr.public_key(), ec.EllipticCurvePublicKey):
            raise Problem('invalid certificate request')
        for other, member in self.state['members'].items():
            for topic in set(commands) & set(member['commands']) if other != name else ():
                raise Problem(f'{topic} already moves {other}. Give each robot its own topic, for example /{name}/cmd_vel')
        ports, before = {}, old['commands'] if old else {}
        for topic in commands:
            free = (port for port in itertools.count(FIRST_PORT) if port not in {*ports.values(), *before.values()})
            ports[topic] = before.get(topic) or next(free)
        ca_cert, ca_key = self._ca()
        start, end = validity(self.state['days'])
        cert = (x509.CertificateBuilder().subject_name(x509_name(f'/{name}')).issuer_name(ca_cert.subject)
                .public_key(csr.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(start).not_valid_after(end)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .sign(ca_key, hashes.SHA256(), default_backend()))
        if old:
            self.state['revoked'].append(old['serial'])
        key = pack(keys[0])
        self.state['members'][name] = {
            'signer': signer_id(keys), 'previous': old['signer'] if old else None, 'renewed': int(time.time()),
            'allowed': [topic for topic in (old or {}).get('allowed', []) if topic not in ports],
            'operator': bool(request['operator']), 'address': address, 'commands': ports,
            # Running nodes of this member use the previous key until they are restarted.
            'keys': [key] + ([k for k in old['keys'] if k != key][:1] if old and previous_until else []),
            'previous_until': int(previous_until),
            'serial': cert.serial_number, 'issued': self.state['version'] + 1, 'certificate': pem(cert),
            'permissions': self._smime(PERMISSIONS.format(name=name, domain=self.state['domain'],
                                                          start=start.isoformat(), end=end.isoformat()))}
        return self.publish()

    @alone
    def revoke(self, name: str) -> str:
        if name not in self.state['members']:
            raise Problem(f'{name} is not a member')
        self.state['revoked'].append(self.state['members'].pop(name)['serial'])
        return self.publish()

    def publish(self) -> str:
        state = self.state
        state['version'] += 1
        ca_cert, ca_key = self._ca()
        start, end = validity(3650)
        crl = x509.CertificateRevocationListBuilder().issuer_name(ca_cert.subject).last_update(start).next_update(end)
        for serial in state['revoked']:
            crl = crl.add_revoked_certificate(
                x509.RevokedCertificateBuilder().serial_number(serial).revocation_date(start).build(default_backend()))
        ml_dsa, ed25519 = self._root_keys()
        fields = ('operator', 'address', 'commands', 'keys', 'previous_until', 'issued', 'certificate', 'permissions')
        blob = seal('bundle', {
            'fleet': state['fleet'], 'version': state['version'], 'domain': state['domain'], 'dds_ca': pem(ca_cert),
            'dds_crl': pem(crl.sign(ca_key, hashes.SHA256(), default_backend())),
            'dds_governance': self._smime(GOVERNANCE.format(domain=state['domain'])),
            'members': {name: {k: m[k] for k in fields if k in m} for name, m in state['members'].items()}}, ml_dsa, ed25519)
        Files.write(self.root / 'fleet.json', json.dumps(state, indent=1), 0o600)
        Files.write(self.root / 'fleet.bundle', blob)
        return blob

    def bundle(self) -> str:
        return (self.root / 'fleet.bundle').read_text()
