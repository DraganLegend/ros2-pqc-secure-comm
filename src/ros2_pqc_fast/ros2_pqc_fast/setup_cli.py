"""Create and exchange the keys of the secure channel.

Each host creates its own identity; only public keys travel. Typical use:

  robot$      pqc_setup init --source-id robot_1 --scope /robot_1
  robot$      pqc_setup channel /cmd_vel --listen 0.0.0.0:47800
  commander$  pqc_setup init --source-id commander_1 --scope /robot_1
  commander$  pqc_setup channel /cmd_vel --to robot_1 --address 10.0.0.2:47800
  # copy each identity.pub to the other host and compare the printed fingerprints, then on both:
  either$     pqc_setup trust --source-id PEER --public-key PEER.pub
"""

import argparse
import hashlib
import os
import sys
import tempfile
from pathlib import Path

import yaml

from ros2_pqc_fast import generate_keys

PUBLIC_KEY_BYTES = 1312


def fingerprint(public_key: bytes) -> str:
    return hashlib.sha256(public_key).hexdigest()


def key_id_of(public_key: bytes) -> str:
    """Tied to the key, so a new key always gets a new id."""
    return 'mldsa44-' + fingerprint(public_key)[:32]


def read_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding='utf-8')) or {}


def write_yaml(path: Path, content: dict) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=f'.{path.stem}-', dir=path.parent)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
        yaml.safe_dump(content, handle, sort_keys=False)
        handle.flush()
        os.fsync(handle.fileno())
        if path.exists():  # the node may run as another user than the one running this tool
            before = path.stat()
            os.fchmod(handle.fileno(), before.st_mode & 0o755)
            if (before.st_uid, before.st_gid) != (os.geteuid(), os.getegid()):
                os.fchown(handle.fileno(), before.st_uid, before.st_gid)
    os.replace(temporary, path)


def new_identity(root: Path, source_id: str) -> dict:
    """Generate a key pair under a fresh name; earlier keys are left in place."""
    number = 1
    while (root / f'identity-{number}.key').exists() or (root / f'identity-{number}.pub').exists():
        number += 1
    private, public = root / f'identity-{number}.key', root / f'identity-{number}.pub'
    generate_keys(str(private), str(public))
    data = public.read_bytes()
    print(f'public key:  {public}\nkey id:      {key_id_of(data)}\nfingerprint: {fingerprint(data)}')
    return {'source_id': source_id, 'key_id': key_id_of(data), 'private_key': private.name}


def init(root: Path, args) -> None:
    config = root / 'fast.yaml'
    for path in (config, root / 'trust_store.yaml'):
        if path.exists():
            raise SystemExit(f'{path} already exists; use "rotate" for a new key')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_yaml(root / 'trust_store.yaml', {'trusted_keys': []})
    write_yaml(config, {
        'identity': new_identity(root, args.source_id),
        'trust_store': 'trust_store.yaml',
        'scope': args.scope,
        'channels': {},
    })


def rotate(root: Path, args) -> None:
    config = read_yaml(root / 'fast.yaml')
    config['identity'] = new_identity(root, config['identity']['source_id'])
    write_yaml(root / 'fast.yaml', config)
    print('Trust the new key on every peer, restart this node, then revoke the old key on the peers.')


def trust(root: Path, args) -> None:
    data = Path(args.public_key).read_bytes()
    if len(data) != PUBLIC_KEY_BYTES:
        raise SystemExit(f'{args.public_key} is not an ML-DSA-44 public key')
    print(f'fingerprint: {fingerprint(data)}')
    if args.fingerprint and args.fingerprint.lower() != fingerprint(data):
        raise SystemExit('fingerprint does not match; the key was not added')
    key_id = key_id_of(data)
    store = read_yaml(root / 'trust_store.yaml')
    entries = store.setdefault('trusted_keys', [])
    if any(e['source_id'] == args.source_id and e['key_id'] == key_id for e in entries):
        raise SystemExit('this key is already in the trust store')
    name = f'{key_id}.pub'
    (root / name).write_bytes(data)
    os.chmod(root / name, 0o644)
    entries.append({
        'source_id': args.source_id, 'key_id': key_id, 'sig_scheme': 'ML_DSA_44',
        'public_key_path': name, 'enabled': True,
    })
    write_yaml(root / 'trust_store.yaml', store)


def revoke(root: Path, args) -> None:
    store = read_yaml(root / 'trust_store.yaml')
    kept = [e for e in store['trusted_keys']
            if e['source_id'] != args.source_id or (args.key_id and e['key_id'] != args.key_id)]
    removed = len(store['trusted_keys']) - len(kept)
    if not removed:
        raise SystemExit('no such key in the trust store')
    write_yaml(root / 'trust_store.yaml', {'trusted_keys': kept})
    print(f'{removed} key(s) removed; running nodes close the session within about a second')


def channel(root: Path, args) -> None:
    config = read_yaml(root / 'fast.yaml')
    entry = dict((config.get('channels') or {}).get(args.topic, {}))
    if args.listen:
        entry['listen'] = args.listen
    if args.to and args.address:
        entry.update(receiver_id=args.to, address=args.address)
    elif args.to or args.address:
        raise SystemExit('--to and --address belong together')
    if not entry:
        raise SystemExit('give --listen, or --to and --address')
    config.setdefault('channels', {})
    config['channels'][args.topic] = entry
    write_yaml(root / 'fast.yaml', config)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dir', default='/etc/ros2_pqc', help='default: /etc/ros2_pqc')
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('init')
    p.add_argument('--source-id', required=True)
    p.add_argument('--scope', required=True, help='same value on both ends, for example the robot name')
    p.set_defaults(run=init)
    commands.add_parser('rotate').set_defaults(run=rotate)
    p = commands.add_parser('trust')
    p.add_argument('--source-id', required=True)
    p.add_argument('--public-key', required=True)
    p.add_argument('--fingerprint', help='refuse the key unless it has this fingerprint')
    p.set_defaults(run=trust)
    p = commands.add_parser('revoke')
    p.add_argument('--source-id', required=True)
    p.add_argument('--key-id')
    p.set_defaults(run=revoke)
    p = commands.add_parser('channel')
    p.add_argument('topic')
    p.add_argument('--listen')
    p.add_argument('--to')
    p.add_argument('--address')
    p.set_defaults(run=channel)
    args = parser.parse_args()
    for folder in (Path(args.dir), Path(args.dir).resolve().parent.parent):
        if (folder / 'host.json').exists():  # it would write the files again, or not read ours at all
            raise SystemExit(f'{folder} belongs to pqc_fleet; use "pqc_fleet renew" and "pqc_fleet revoke"')
    args.run(Path(args.dir), args)
    return 0


if __name__ == '__main__':
    sys.exit(main())
