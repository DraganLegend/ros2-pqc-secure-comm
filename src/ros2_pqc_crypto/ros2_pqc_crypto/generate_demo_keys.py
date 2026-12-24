from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path

import yaml

from ros2_pqc_crypto.key_store import TrustStore
from ros2_pqc_crypto.oqs_backend import oqs


def _replace_file(path: Path, data: bytes, mode: int) -> None:
    """Replace ``path`` in one step. Readers see the old or the new content, never with a wider mode."""
    descriptor, temporary = tempfile.mkstemp(prefix=f'.{path.stem}-', suffix='.key', dir=path.parent)  # mode 0600
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def _entries_to_keep(trust_store_path: Path, public_key_path: Path, identity: tuple) -> list:
    """Existing entries, except the one being replaced and any that use the replaced public key file."""
    if not trust_store_path.exists():
        return []
    TrustStore.from_file(trust_store_path)  # refuse to rewrite a store that is not valid
    payload = yaml.safe_load(trust_store_path.read_text(encoding='utf-8')) or {}
    kept = []
    for entry in payload.get('trusted_keys', []):
        entry_path = trust_store_path.parent / Path(entry['public_key_path']).expanduser()
        if (entry['source_id'], entry['key_id']) == identity:
            continue
        if entry_path.resolve() == public_key_path.resolve():
            print(f"removed trust entry whose key file was replaced: ({entry['source_id']}, {entry['key_id']})")
            continue
        kept.append(entry)
    return kept


def generate_demo_keys(
    *,
    keys_dir: str | Path,
    source_id: str,
    key_id: str,
    overwrite: bool,
) -> None:
    if oqs is None:
        raise RuntimeError('Python package "oqs" is required to generate ML-DSA-44 demo keys.')

    root = Path(keys_dir).expanduser()
    signer_dir = root / 'signer'
    trust_dir = root / 'trust'
    private_key_path = signer_dir / 'mldsa44_private.key'
    public_key_path = trust_dir / 'demo_source_mldsa44_pub.key'
    trust_store_path = trust_dir / 'trust_store.yaml'

    signer_dir.mkdir(parents=True, exist_ok=True)
    trust_dir.mkdir(parents=True, exist_ok=True)

    if not overwrite:
        existing = [path for path in (private_key_path, public_key_path, trust_store_path) if path.exists()]
        if existing:
            formatted = ', '.join(str(path) for path in existing)
            raise FileExistsError(f'Key material already exists; pass --overwrite to replace: {formatted}')

    kept = _entries_to_keep(trust_store_path, public_key_path, (source_id, key_id))

    with oqs.Signature('ML-DSA-44') as signer:
        public_key = signer.generate_keypair()
        private_key = signer.export_secret_key()

    _replace_file(private_key_path, private_key, 0o600)
    _replace_file(public_key_path, public_key, 0o644)

    trust_store = {
        'trusted_keys': [
            *kept,
            {
                'source_id': source_id,
                'key_id': key_id,
                'sig_scheme': 'ML_DSA_44',
                'public_key_path': public_key_path.name,
                'enabled': True,
            },
        ]
    }
    _replace_file(trust_store_path, yaml.safe_dump(trust_store, sort_keys=False).encode('utf-8'), 0o644)

    print(f'wrote private key: {private_key_path}')
    print(f'wrote public key: {public_key_path}')
    print(f'wrote trust store: {trust_store_path}')


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description='Generate demo ML-DSA-44 keys for ros2-pqc-secure-comm.')
    parser.add_argument('--keys-dir', default='/ros2_ws/src/keys')
    parser.add_argument('--source-id', default='demo_source')
    parser.add_argument('--key-id', default='demo_mldsa44_key_1')
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args(argv)

    generate_demo_keys(
        keys_dir=args.keys_dir,
        source_id=args.source_id,
        key_id=args.key_id,
        overwrite=args.overwrite,
    )
