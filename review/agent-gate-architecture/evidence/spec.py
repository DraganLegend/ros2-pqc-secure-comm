"""Executable specification: signature suites and evidence log of the agent gate. A design artefact, NOT product code.

Reads top to bottom: suites -> one signed envelope -> signed key list -> what the gate writes -> what the witness signs ->
what a third party checks. Private keys live in memory only.
"""
import base64
import hashlib
import json
import secrets
from typing import NamedTuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, mldsa

LABEL = b'ros2-agent-gate signature v1\0'  # first bytes of every signed message
KINDS = ('boot session request ticket approval decision start result stop refuse policy revoke checkpoint').split()
NEEDS_APPROVAL = ('approve', 'supervised')
START_WITHIN_MS = 10_000  # after the approval
BEGIN = '0' * 64  # `prev` of the first line


class Refused(Exception):
    def __init__(self, code, text=''):
        super().__init__(f'{code}: {text}')
        self.code = code


def digest(data) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def frame(*fields: bytes) -> bytes:
    """Every field with its length in front, so that no two lists of fields give the same bytes."""
    return b''.join(len(field).to_bytes(4, 'big') + field for field in fields)


def compact(value) -> str:
    return json.dumps(value, separators=(',', ':'))


def strict(text: str) -> dict:
    """JSON object without duplicate names, NaN or Infinity."""
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise Refused('format', 'duplicate name')
        return dict(pairs)

    def constant(name):
        raise Refused('format', name)
    try:
        value = json.loads(text, object_pairs_hook=unique, parse_constant=constant)
    except (ValueError, TypeError, RecursionError) as exc:
        raise Refused('format', exc) from None
    if not isinstance(value, dict):
        raise Refused('format', 'not an object')
    return value


# ---------------------------------------------------------------- suites
class Fido2Emulation:
    """EMULATION of a FIDO2 key with a P-256 key in software: same bytes, none of the hardware's protection. `flags` is what
    a real key sets by itself: 1 = somebody touched it, 4 = PIN or fingerprint checked. The device's own signature counter is
    sent but not judged, because a verifier without memory cannot."""
    SITE, ORIGIN = 'agent-gate.example', 'https://agent-gate.example'

    def __init__(self):
        self.key, self.flags, self.count = ec.generate_private_key(ec.SECP256R1()), 1 | 4, 0

    generate = classmethod(lambda cls: cls())

    def public_key(self):
        return Fido2Public(self.key.public_key())

    def sign(self, message: bytes) -> bytes:
        self.count += 1
        authenticator = hashlib.sha256(self.SITE.encode()).digest() + bytes([self.flags]) + self.count.to_bytes(4, 'big')
        challenge = base64.urlsafe_b64encode(hashlib.sha256(message).digest()).rstrip(b'=').decode()
        client = compact({'type': 'webauthn.get', 'challenge': challenge, 'origin': self.ORIGIN}).encode()
        signature = self.key.sign(authenticator + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return frame(authenticator, client, signature)


class Fido2Public:
    def __init__(self, key):
        self.key = key

    @classmethod
    def from_public_bytes(cls, raw):
        return cls(ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw))

    def public_bytes_raw(self):
        return self.key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

    def verify(self, blob: bytes, message: bytes):
        fields, rest = [], blob
        while rest:
            size = int.from_bytes(rest[:4], 'big')
            fields.append(rest[4:4 + size])
            rest = rest[4 + size:]
        if len(fields) != 3 or frame(*fields) != blob:
            raise InvalidSignature
        authenticator, client, signature = fields
        self.key.verify(signature, authenticator + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        said = strict(client.decode())
        challenge = base64.urlsafe_b64encode(hashlib.sha256(message).digest()).rstrip(b'=').decode()
        if said['type'] != 'webauthn.get' or said['challenge'] != challenge:
            raise InvalidSignature
        if said['origin'] != Fido2Emulation.ORIGIN or authenticator[:32] != hashlib.sha256(Fido2Emulation.SITE.encode()).digest():
            raise Refused('fido2-site', said['origin'])
        if authenticator[32] & 5 != 5:
            raise Refused('fido2-user', 'not touched, or no PIN or fingerprint')


class Suite(NamedTuple):
    name: str
    level: int  # NIST category of the post-quantum part, 0 = none. Suite numbers are names, not an order.
    parts: tuple  # (private class, public class); all of them must verify


ED25519 = (ed25519.Ed25519PrivateKey, ed25519.Ed25519PublicKey)
SUITES = {
    1: Suite('ML-DSA-65+Ed25519', 3, ((mldsa.MLDSA65PrivateKey, mldsa.MLDSA65PublicKey), ED25519)),
    2: Suite('ML-DSA-44+Ed25519', 2, ((mldsa.MLDSA44PrivateKey, mldsa.MLDSA44PublicKey), ED25519)),
    3: Suite('ML-DSA-87', 5, ((mldsa.MLDSA87PrivateKey, mldsa.MLDSA87PublicKey),)),
    16: Suite('ES256 FIDO2 (emulated)', 0, ((Fido2Emulation, Fido2Public),)),
}


# ---------------------------------------------------------------- one signed envelope
def key_id(suite: int, publics) -> str:
    return digest(b'ros2-agent-gate key\0' + frame(suite.to_bytes(2, 'big'), *publics))[:32]


class Key:
    def __init__(self, role: str, suite: int):
        self.role, self.suite = role, suite
        self.parts = [private.generate() for private, _ in SUITES[suite].parts]
        self.publics = [part.public_key().public_bytes_raw() for part in self.parts]
        self.kid = key_id(suite, self.publics)

    def record(self, first=1, end=None) -> dict:
        """Counts in key-list versions `first` <= v < `end`."""
        return {'kid': self.kid, 'suite': self.suite, 'role': self.role, 'first': first, 'end': end,
                'publics': [base64.b64encode(raw).decode() for raw in self.publics]}


def message(suite: int, kid: str, role: str, kind: str, payload: bytes) -> bytes:
    return LABEL + frame(suite.to_bytes(2, 'big'), kid.encode(), role.encode(), kind.encode(), payload)


def sign(key: Key, role: str, kind: str, payload: bytes) -> str:
    signed = message(key.suite, key.kid, role, kind, payload)
    return compact({'suite': key.suite, 'kid': key.kid, 'role': role, 'kind': kind, 'payload': payload.decode(),
                    'sig': [base64.b64encode(part.sign(signed)).decode() for part in key.parts]})


ENVELOPE = {'suite': int, 'kid': str, 'role': str, 'kind': str, 'payload': str, 'sig': list}


def verify(keys: 'KeyList', envelope: str, role: str, kind: str) -> str:
    """The payload, if a key that the signed key list allows for this role made it for this kind. The envelope's own
    words about suite and role are only compared, never followed."""
    env = strict(envelope)
    if {name: type(value) for name, value in env.items()} != ENVELOPE:
        raise Refused('format', 'envelope fields')
    record = keys.records.get(env['kid'])
    if record is None:
        raise Refused('unknown-key', env['kid'])
    suite = SUITES[record['suite']]
    if env['suite'] != record['suite']:
        raise Refused('suite', f"envelope says {env['suite']}, key list says {record['suite']}")
    if record['role'] != role or env['role'] != role:
        raise Refused('role', f"{record['role']} key used as {env['role']}, needed {role}")
    if env['kind'] != kind:
        raise Refused('kind', f"{env['kind']} instead of {kind}")
    if env['kid'] in keys.revoked:
        raise Refused('revoked', env['kid'])
    if keys.version < record['first'] or record['end'] is not None and keys.version >= record['end']:
        raise Refused('key-version', f"key does not count in key list {keys.version}")
    if suite.level < keys.minimum[role]:
        raise Refused('minimum', f'{suite.name} is too weak for {role}')
    if len(env['sig']) != len(suite.parts):
        raise Refused('signature', f'{suite.name} needs {len(suite.parts)} signatures')
    try:
        signed = message(record['suite'], record['kid'], role, kind, env['payload'].encode())
        for (_, public), raw, signature in zip(suite.parts, record['publics'], env['sig']):
            public.from_public_bytes(base64.b64decode(raw)).verify(base64.b64decode(signature, validate=True), signed)
    except (InvalidSignature, ValueError, TypeError, KeyError):
        raise Refused('signature', suite.name) from None
    return env['payload']


# ---------------------------------------------------------------- signed key list
class KeyList:
    """Validity is counted in key-list versions, not in times: a robot may boot with a wrong clock, and whoever sets its
    clock must not bring an old key back. The version only goes up and is signed."""

    def __init__(self, version, minimum, records, revoked=()):
        self.version, self.minimum, self.revoked = version, minimum, set(revoked)
        self.records = {record['kid']: record for record in records}

    @staticmethod
    def issue(authority: Key, version: int, records: list, minimum: dict) -> str:
        """`minimum`: lowest level per role, so that a FIDO2 approver is a visible exception and not a hole for all."""
        content = {'version': version, 'minimum': minimum, 'keys': records}
        return sign(authority, 'authority', 'keylist', compact(content).encode())

    @classmethod
    def accept(cls, authority: dict, text: str, current=None) -> 'KeyList':
        """`authority` is the record that robot and verifier hold from the beginning."""
        payload = verify(cls(1, {'authority': 1}, [authority]), text, 'authority', 'keylist')
        if current and digest(payload) == current.digest:
            return current  # the same list again, after a restart
        content = strict(payload)
        if current and content['version'] <= current.version:
            raise Refused('rollback', f"key list {content['version']} after {current.version}")
        seen = set()
        for record in content['keys']:
            publics = [base64.b64decode(raw) for raw in record['publics']]
            if record['kid'] != key_id(record['suite'], publics):
                raise Refused('keylist', 'key id does not belong to the key')
            if seen & set(publics):
                raise Refused('keylist', 'one key in two records: a key has one suite and one role')
            seen |= set(publics)
        result = cls(content['version'], content['minimum'], content['keys'], current.revoked if current else ())
        result.digest = digest(payload)
        return result


# ---------------------------------------------------------------- what the gate writes
class Log:
    """Every line is signed by the gate and holds `prev`. Agent and approver cannot sign `prev` (they do not know it), so
    their signed envelopes are carried inside, unchanged, as `signed`."""

    def __init__(self, key: Key):
        self.key, self.lines, self.epoch, self.t = key, [], None, 0

    def add(self, kind: str, **body) -> str:
        head = {'prev': digest(self.lines[-1]) if self.lines else BEGIN, 'epoch': self.epoch, 't': self.t}
        self.lines.append(sign(self.key, 'gate', kind, compact({**head, **body}).encode()))
        return self.lines[-1]

    def boot(self, keylist: str):
        """Tickets of an earlier epoch are void. The key list is in the line, so that the log can be checked by itself."""
        self.epoch, self.t = secrets.token_hex(16), 0
        self.add('boot', keylist=keylist)

    def checkpoint(self):
        self.add('checkpoint', count=len(self.lines), head=digest(self.lines[-1]))

    def text(self) -> str:
        return ''.join(line + '\n' for line in self.lines)


# ---------------------------------------------------------------- what the witness signs
class Witness:
    """On another machine. Remembers how far it has signed and signs only a continuation of that."""

    def __init__(self, key: Key):
        self.key, self.count, self.head = key, 0, BEGIN

    def countersign(self, keys: KeyList, new_lines: list, time: str) -> str:
        """`new_lines` end with the gate's checkpoint line. `time` is the witness's own clock."""
        verify(keys, new_lines[-1], 'gate', 'checkpoint')
        head = self.head
        for line in new_lines:
            if strict(strict(line)['payload'])['prev'] != head:
                raise Refused('fork', 'does not continue what was signed before')
            head = digest(line)
        self.count, self.head = self.count + len(new_lines), head
        return sign(self.key, 'witness', 'checkpoint', compact({'count': self.count, 'head': head, 'time': time}).encode())


# ---------------------------------------------------------------- what a third party checks
class Audit:
    """`problems` is a list of (line number, code, text); line 0 = the log as a whole. `witnessed` = lines that a witness
    has seen; the lines after them rest on the gate's word alone.
    `known_version`: the newest key list the verifier has heard of. Without it nobody can notice that log, key list and
    checkpoint are all old together."""

    def __init__(self, text: str, authority: dict, checkpoint, known_version=1):
        self.authority, self.problems, self.number, self.witnessed = authority, [], 0, 0
        self.keys, self.epoch, self.epochs, self.t = None, None, set(), 0
        self.counters, self.requests, self.tickets, self.answers = {}, {}, {}, {}
        self.decisions, self.started, self.used = {}, set(), set()
        lines = text.split('\n')
        if lines.pop():
            self.problem('torn', 'the last line is not complete')
        previous = BEGIN
        for self.number, line in enumerate(lines, 1):
            self.guarded(self.line, line, previous)
            previous = digest(line)
        self.number = 0
        if not self.keys or self.keys.version < known_version:
            self.problem('old-keylist', f'the log ends before key list {known_version}')
        self.guarded(self.end, lines, checkpoint)

    def problem(self, code, text=''):
        self.problems.append((self.number, code, str(text)))

    def guarded(self, check, *args):
        try:
            check(*args)
        except Refused as exc:
            self.problem(exc.code, exc)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            self.problem('format', repr(exc))

    def line(self, line, previous):
        kind, body = strict(line)['kind'], strict(strict(line)['payload'])
        if body['prev'] != previous:
            self.problem('chain', 'a line before this one was changed, removed or moved')
        if 'keylist' in body:
            self.keys = KeyList.accept(self.authority, body['keylist'], self.keys)
        if self.keys is None:
            raise Refused('no-keylist')
        verify(self.keys, line, 'gate', kind)
        if kind not in KINDS:
            raise Refused('format', f'unknown kind {kind}')
        if kind == 'boot':
            if body['epoch'] in self.epochs:
                self.problem('epoch', 'used before')
            self.epoch, self.t = body['epoch'], 0
            self.epochs.add(self.epoch)
            self.requests, self.decisions = {}, {}
        if body['epoch'] != self.epoch:
            raise Refused('epoch', 'changed without a boot')
        if body['t'] < self.t:
            self.problem('clock', 'went backwards')
        self.t = body['t']
        getattr(self, 'on_' + kind, lambda _: None)(body)

    def on_request(self, body):
        payload = verify(self.keys, body['signed'], 'agent', 'request')
        request = strict(payload)
        if request['n'] <= self.counters.get(request['session'], 0):
            self.problem('replay', 'request counter')
        self.counters[request['session']] = request['n']
        self.requests[digest(payload)] = strict(body['signed'])['kid']

    def on_ticket(self, body):
        which = digest(body['ticket'])
        if which in self.tickets:
            raise Refused('replay', 'a ticket written again would live longer')
        self.tickets[which] = strict(body['ticket']), body['t']

    def on_approval(self, body):
        """Only accepted answers have this kind; one that the gate does not accept is a `refuse`. The first answer counts."""
        answer = strict(verify(self.keys, body['signed'], 'approver', 'approval'))
        if answer['digest'] not in self.tickets:
            raise Refused('approval-digest', 'signed something else than a ticket of this log')
        ticket, asked = self.tickets[answer['digest']]
        if ticket['epoch'] != self.epoch:
            self.problem('ticket-epoch', 'answer to a ticket from before a restart')
        if body['t'] > asked + ticket['expires_in_ms']:
            self.problem('expired', 'answer after the end of the ticket')
        self.answers.setdefault(answer['digest'], (answer['decision'], body['t'], strict(body['signed'])['kid']))

    def on_decision(self, body):
        if body['request'] not in self.requests:
            self.problem('decision-without-request', 'no signed request of the agent')
        self.decisions[body['request']] = body

    def on_start(self, body):
        decision = self.decisions.get(body['request'])
        if decision is None or decision['decision'] != 'allow':
            raise Refused('start-without-decision')
        if self.requests.get(body['request']) in self.keys.revoked:
            self.problem('revoked', 'the agent was revoked between the request and the start')
        if body['request'] in self.started:
            self.problem('started-twice')
        self.started.add(body['request'])
        if body['action'] != decision['action']:
            self.problem('action', 'started something else than decided')
        if decision['class'] in NEEDS_APPROVAL:
            self.approved(decision['ticket'], body)

    def approved(self, which, body):
        answer, answered, person = self.answers.get(which, (None, 0, None))
        if answer != 'approve':
            raise Refused('start-without-approval')
        if person in self.keys.revoked:
            self.problem('revoked', 'the approver was revoked between the approval and the start')
        ticket, asked = self.tickets[which]
        if which in self.used:
            self.problem('approval-reused')
        self.used.add(which)
        if ticket['epoch'] != self.epoch:
            self.problem('ticket-epoch', 'started with a ticket from before a restart')
        if ticket['request'] != body['request'] or ticket['action'] != body['action']:
            self.problem('approval-other-action', 'the person approved something else')
        if body['t'] > min(asked + ticket['expires_in_ms'], answered + START_WITHIN_MS):
            self.problem('expired', 'started too late')

    def on_revoke(self, body):
        self.keys.revoked.add(body['kid'])

    def on_checkpoint(self, body):
        if body['count'] != self.number - 1 or body['head'] != body['prev']:
            self.problem('checkpoint', 'the gate counted wrong')

    def end(self, lines, checkpoint):
        if checkpoint is None:
            raise Refused('no-checkpoint', 'nobody but the gate says where this log ends')
        point = strict(verify(self.keys, checkpoint, 'witness', 'checkpoint'))
        if not 1 <= point['count'] <= len(lines):
            raise Refused('tail', f"{point['count'] - len(lines)} lines are missing at the end")
        if digest(lines[point['count'] - 1]) != point['head']:
            raise Refused('anchor', f"line {point['count']} is not the one the witness saw")
        self.witnessed = point['count']
