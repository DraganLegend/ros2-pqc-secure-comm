import pytest

from ros2_pqc_crypto.errors import KeyStoreError
from ros2_pqc_crypto.key_store import TrustStore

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
