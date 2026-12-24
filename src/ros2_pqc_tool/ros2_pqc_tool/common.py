"""Files, fingerprints and the hybrid signature of the fleet authority."""
import base64
import contextlib
import hashlib
import io
import json
import os
import re
import tempfile
import warnings
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):  # liboqs-python reports its version
    warnings.simplefilter('ignore')
    from ros2_pqc_crypto.oqs_backend import OqsMlDsa44Backend

NAME = re.compile(r'[a-z][a-z0-9_]{0,62}')
TOPIC = re.compile(r'(/[A-Za-z_][A-Za-z0-9_]*)+')
ADDRESS = re.compile(r'\d{1,3}(\.\d{1,3}){3}')

# Named in every signed file. To change the algorithms, add an entry; old files keep naming the old one.
ALGORITHM = 'ML-DSA-44+Ed25519'


class Problem(Exception):
    """Something the person can act on. Shown without a traceback."""


class Files:
    """Files belong to the user who runs the nodes, also when the tool runs with sudo. Not those of the authority."""

    owner = None  # (uid, gid)

    @classmethod
    def write(cls, path: Path, data, mode=0o644, owned=True):
        """Replace the file as a whole, so that a reader or a power cut never sees half of it."""
        data = data if isinstance(data, bytes) else data.encode()
        descriptor, temporary = tempfile.mkstemp(prefix='.tmp-', dir=path.parent)
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fchmod(handle.fileno(), mode)
            if owned and cls.owner:
                os.fchown(handle.fileno(), *cls.owner)
            os.fsync(handle.fileno())
        os.replace(temporary, path)

    @classmethod
    def directory(cls, path: Path, mode=0o755, owned=True):
        if path.is_dir():
            return
        cls.directory(path.parent, owned=owned)
        path.mkdir(mode=mode)
        if owned and cls.owner:
            os.chown(path, *cls.owner)


def fingerprint(data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()[:32]
    return '-'.join(digest[i:i + 4] for i in range(0, 32, 4))


def pack(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def unpack(text: str) -> bytes:
    return base64.b64decode(text, validate=True)


def private_pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def raw_public(key) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def seal(kind: str, content: dict, ml_dsa: tuple, ed25519: Ed25519PrivateKey) -> str:
    """Sign with both algorithms. `kind` keeps one sort of file from being used as another."""
    body = json.dumps(content, sort_keys=True, separators=(',', ':'))
    message = f'{ALGORITHM}\0{kind}\0{body}'.encode()
    secret, public = ml_dsa
    return json.dumps({'kind': kind, 'algorithm': ALGORITHM, 'body': body,
                       'public_keys': [pack(public), pack(raw_public(ed25519.public_key()))],
                       'signatures': [pack(OqsMlDsa44Backend().sign(secret, message)), pack(ed25519.sign(message))]})


def unseal(kind: str, blob: str):
    """Returns the content and the signer's (ML-DSA, Ed25519) public keys. Both signatures must be valid."""
    try:
        outer = json.loads(blob)
        if outer['algorithm'] != ALGORITHM:
            raise ValueError(f"unknown algorithm {outer['algorithm']}")
        if outer['kind'] != kind:
            raise ValueError(f"this is a {outer['kind']}")
        body = outer['body']
        message = f'{ALGORITHM}\0{kind}\0{body}'.encode()
        ml_dsa, ed25519 = map(unpack, outer['public_keys'])
        first, second = map(unpack, outer['signatures'])
        if not OqsMlDsa44Backend().verify(ml_dsa, message, first):
            raise ValueError('wrong ML-DSA signature')
        Ed25519PublicKey.from_public_bytes(ed25519).verify(second, message)
        return json.loads(body), (ml_dsa, ed25519)
    except InvalidSignature:
        raise Problem(f'not a valid {kind}: wrong Ed25519 signature') from None
    except (ValueError, KeyError, TypeError) as exc:
        raise Problem(f'not a valid {kind}: {exc}') from None


def signer_id(keys) -> str:
    return fingerprint(ALGORITHM.encode() + b'\0' + b''.join(keys))


def check_member(name: str, address: str, commands) -> None:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise Problem('the name must start with a lower-case letter and contain only a-z, 0-9 and _')
    if address and not ADDRESS.fullmatch(address):
        raise Problem('the address must be an IPv4 address')
    if not all(isinstance(topic, str) and TOPIC.fullmatch(topic) for topic in commands):
        raise Problem('a command topic must be a full name such as /cmd_vel')
