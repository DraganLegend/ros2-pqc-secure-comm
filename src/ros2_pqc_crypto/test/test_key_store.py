import pytest

from ros2_pqc_crypto.errors import KeyStoreError
from ros2_pqc_crypto.key_store import TrustStore, loose_permissions

ENTRY = """- source_id: demo_source
  key_id: k1
  sig_scheme: ML_DSA_44
  public_key_path: pub.key
"""


def _write(tmp_path, body):
    (tmp_path / 'pub.key').write_bytes(b'public-key')
    path = tmp_path / 'trust_store.yaml'
    path.write_text(body, encoding='utf-8')
    return path


def _key(store):
    return store.get_public_key(source_id='demo_source', key_id='k1', sig_scheme=1)


@pytest.mark.parametrize('body', [
    'trusted_keys:\n' + ENTRY + '  enabled: "false"\n',
    'trusted_keys:\n' + ENTRY + '  enabled: 1\n',
    'trusted_keys:\n' + ENTRY + '  enabled:\n',
    'trusted_keys:\n' + ENTRY + '  enabled: true\n  revoked: true\n',
    'trusted_keys:\n' + ENTRY + '  enabled: false\n  enabled: true\n',
    'trusted_keys:\n' + (ENTRY + '  enabled: true\n') * 2,
    'trusted_keys:\n' + ENTRY.replace('demo_source', '7') + '  enabled: true\n',
    'trusted_keys:\n' + ENTRY.replace('ML_DSA_44', 'true') + '  enabled: true\n',
    'trusted_keys: []\ntrusted_key: []\n',
    '- not a mapping\n',
    'trusted_keys: [\n',
])
def test_ambiguous_store_is_refused(tmp_path, body) -> None:
    with pytest.raises(KeyStoreError):
        TrustStore.from_file(_write(tmp_path, body))


def test_enabled_must_be_explicit(tmp_path) -> None:
    assert _key(TrustStore.from_file(_write(tmp_path, 'trusted_keys:\n' + ENTRY))) is None
    path = _write(tmp_path, 'trusted_keys:\n' + ENTRY + '  enabled: true\n')
    assert _key(TrustStore.from_file(path)) == b'public-key'


def test_reload_applies_edits_and_fails_closed(tmp_path) -> None:
    enabled = 'trusted_keys:\n' + ENTRY + '  enabled: true\n'
    path = _write(tmp_path, enabled)
    store = TrustStore.from_file(path)
    assert not store.reload_if_changed()

    path.write_text(enabled.replace('true', 'false'), encoding='utf-8')
    assert store.reload_if_changed() and _key(store) is None

    path.write_text(enabled, encoding='utf-8')
    assert store.reload_if_changed() and _key(store) == b'public-key'

    for breakage in (lambda: path.write_text('trusted_keys: [', encoding='utf-8'), path.unlink):
        breakage()
        for _ in range(2):
            with pytest.raises(KeyStoreError):
                store.reload_if_changed()
            assert _key(store) is None

    path.write_text(enabled, encoding='utf-8')
    assert store.reload_if_changed() and _key(store) == b'public-key'


def test_unloaded_store_trusts_nothing_until_the_file_appears(tmp_path) -> None:
    store = TrustStore.unloaded(tmp_path / 'trust_store.yaml')
    assert _key(store) is None
    with pytest.raises(KeyStoreError):
        store.reload_if_changed()
    _write(tmp_path, 'trusted_keys:\n' + ENTRY + '  enabled: true\n')
    assert store.reload_if_changed() and _key(store) == b'public-key'


def test_permission_warnings_cover_every_way_to_change_trust(tmp_path) -> None:
    tmp_path.chmod(0o755)
    path = _write(tmp_path, 'trusted_keys:\n' + ENTRY + '  enabled: true\n')
    for file in (path, tmp_path / 'pub.key'):
        file.chmod(0o644)
    store = TrustStore.from_file(path)
    assert store.permission_warnings() == []
    for target, normal in ((path, 0o644), (tmp_path / 'pub.key', 0o644), (tmp_path, 0o755)):
        for mode in (normal | 0o020, normal | 0o002):
            target.chmod(mode)
            warnings = store.permission_warnings()
            assert len(warnings) == 1 and f'{target} has mode {mode:04o}' in warnings[0]
        target.chmod(normal)


def test_private_file_must_not_be_readable_by_others(tmp_path) -> None:
    path = tmp_path / 'private.key'
    path.write_bytes(b'x')
    for mode, warned in ((0o600, False), (0o400, False), (0o640, True), (0o604, True)):
        path.chmod(mode)
        assert bool(loose_permissions(path, 0o077)) is warned
    assert loose_permissions(tmp_path / 'missing', 0o077) is None
