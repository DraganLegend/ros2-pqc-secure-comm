from __future__ import annotations

import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

from .constants import SIG_SCHEME_NAME_TO_ID
from .errors import KeyStoreError


ENTRY_FIELDS = {'source_id', 'key_id', 'sig_scheme', 'public_key_path', 'enabled'}


class _UniqueKeyLoader(yaml.SafeLoader):
    """Reject repeated mapping keys instead of silently keeping the last one."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            if not isinstance(key_node, yaml.ScalarNode):
                continue
            if key_node.value in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f'duplicate key {key_node.value!r}', key_node.start_mark
                )
            seen.add(key_node.value)
        return super().construct_mapping(node, deep=deep)


def load_key_bytes(path: str | Path) -> bytes:
    key_path = Path(path).expanduser()
    if not key_path.is_file():
        raise KeyStoreError(f'Key file does not exist: {key_path}')
    return key_path.read_bytes()


def loose_permissions(path: str | Path, forbidden: int) -> Optional[str]:
    """Describe ``path`` if other users have any of the ``forbidden`` mode bits."""
    try:
        mode = Path(path).expanduser().stat().st_mode
    except OSError:
        return None  # reported when the file is loaded
    if stat.S_ISDIR(mode) and mode & stat.S_ISVTX:
        return None  # others cannot replace files in a sticky directory
    if not mode & forbidden:
        return None
    return f'{path} has mode {stat.S_IMODE(mode):04o}, which gives other users access; remove {mode & forbidden:03o}.'


@dataclass(frozen=True)
class TrustedKey:
    source_id: str
    key_id: str
    sig_scheme: int
    public_key_path: Path
    enabled: bool


class TrustStore:
    def __init__(self, keys: Dict[Tuple[str, str], TrustedKey]) -> None:
        self._keys = keys
        self._path: Optional[Path] = None
        self._version: Optional[tuple] = None

    @classmethod
    def from_file(cls, trust_store_path: str | Path) -> 'TrustStore':
        store = cls.unloaded(trust_store_path)
        store.reload_if_changed()
        return store

    @classmethod
    def unloaded(cls, trust_store_path: str | Path) -> 'TrustStore':
        """A store that trusts no key until ``reload_if_changed`` succeeds."""
        store = cls({})
        store._path = Path(trust_store_path).expanduser()
        return store

    def permission_warnings(self) -> List[str]:
        """Whoever can write these files or replace them decides which keys are trusted."""
        files = [self._path, *(key.public_key_path for key in self._keys.values() if key.enabled)]
        paths = dict.fromkeys(path for file in files for path in (file, file.parent))
        return [warning for path in paths if (warning := loose_permissions(path, 0o022))]

    def reload_if_changed(self) -> bool:
        """Pick up edits to the store file. Returns True if it was loaded again.

        No key is trusted while the file is missing or invalid; the next call retries.
        """
        version = _file_version(self._path)
        if version is not None and version == self._version:
            return False
        self._keys, self._version = {}, None
        self._keys = self._parse(self._path)
        self._version = version
        return True

    @staticmethod
    def _parse(store_path: Path) -> Dict[Tuple[str, str], TrustedKey]:
        if not store_path.is_file():
            raise KeyStoreError(f'Trust store does not exist: {store_path}')

        try:
            with store_path.open('r', encoding='utf-8') as handle:
                payload = yaml.load(handle, Loader=_UniqueKeyLoader) or {}
        except (yaml.YAMLError, UnicodeDecodeError) as exc:
            raise KeyStoreError(f'Trust store is not valid YAML: {exc}') from exc
        if not isinstance(payload, dict):
            raise KeyStoreError('Trust store must be a mapping.')
        _reject_unknown_fields(payload, {'trusted_keys'}, 'Trust store')

        trusted_keys = payload.get('trusted_keys', [])
        if not isinstance(trusted_keys, list):
            raise KeyStoreError('trust_store.yaml must contain a "trusted_keys" list.')

        keys: Dict[Tuple[str, str], TrustedKey] = {}
        for entry in trusted_keys:
            if not isinstance(entry, dict):
                raise KeyStoreError('Each trust store entry must be a mapping.')

            source_id = entry.get('source_id')
            key_id = entry.get('key_id')
            for name, value in (('source_id', source_id), ('key_id', key_id)):
                if not isinstance(value, str) or not value:
                    raise KeyStoreError(f'{name} must be a non-empty string, got {value!r}.')
            label = f'Trust store entry ({source_id}, {key_id})'
            _reject_unknown_fields(entry, ENTRY_FIELDS, label)
            if (source_id, key_id) in keys:
                raise KeyStoreError(f'{label} is defined more than once.')

            sig_scheme = _parse_sig_scheme(entry.get('sig_scheme'))
            public_key_path = _resolve_relative_path(store_path.parent, entry.get('public_key_path'))
            enabled = entry.get('enabled', False)
            if not isinstance(enabled, bool):
                raise KeyStoreError(f'{label}: enabled must be true or false, got {enabled!r}.')

            keys[(source_id, key_id)] = TrustedKey(
                source_id=source_id,
                key_id=key_id,
                sig_scheme=sig_scheme,
                public_key_path=public_key_path,
                enabled=enabled,
            )

        return keys

    def get_public_key(
        self,
        *,
        source_id: str,
        key_id: str,
        sig_scheme: int,
    ) -> Optional[bytes]:
        entry = self._keys.get((source_id, key_id))
        if entry is None or not entry.enabled or entry.sig_scheme != sig_scheme:
            return None
        return load_key_bytes(entry.public_key_path)


def _file_version(path: Path) -> Optional[tuple]:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _reject_unknown_fields(mapping: dict, allowed: set, label: str) -> None:
    unknown = sorted(str(name) for name in mapping if name not in allowed)
    if unknown:
        raise KeyStoreError(f'{label} has unknown fields: {", ".join(unknown)}')


def _parse_sig_scheme(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value in SIG_SCHEME_NAME_TO_ID:
        return SIG_SCHEME_NAME_TO_ID[value]
    raise KeyStoreError(f'Unsupported trust-store sig_scheme: {value!r}')


def _resolve_relative_path(base_dir: Path, raw_path: object) -> Path:
    if not isinstance(raw_path, str) or not raw_path:
        raise KeyStoreError('public_key_path must be a non-empty string.')

    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return candidate

    return (base_dir / candidate).resolve()
