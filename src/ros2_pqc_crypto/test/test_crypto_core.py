from pathlib import Path

import pytest
import yaml
from geometry_msgs.msg import Twist

from ros2_pqc_crypto.adapters import TwistAdapter, is_finite_twist, scoped_topic_name
from ros2_pqc_crypto.constants import SIG_SCHEME_ML_DSA_44
from ros2_pqc_crypto.replay_window import ReplayWindow
from ros2_pqc_crypto.key_store import TrustStore


def _twist(linear_x: float = 1.0, angular_z: float = 0.1) -> Twist:
    msg = Twist()
    msg.linear.x = linear_x
    msg.angular.z = angular_z
    return msg


def _canonical(adapter: TwistAdapter, msg: Twist, *, sequence: int = 1) -> bytes:
    return adapter.build_canonical_bytes(
        msg,
        topic_name='/cmd_vel/raw',
        source_id='demo_source',
        key_id='demo_key',
        source_stamp_ns=123456789,
        sequence=sequence,
        ttl_ms=250,
    )


def test_twist_adapter_builds_deterministic_canonical_bytes() -> None:
    adapter = TwistAdapter()
    msg = _twist()

    first = _canonical(adapter, msg)
    second = _canonical(adapter, msg)

    assert first == second
    assert _canonical(adapter, msg, sequence=2) != first
    assert _canonical(adapter, _twist(linear_x=2.0)) != first


def test_canonical_bytes_match_a_fixed_vector() -> None:
    """Written out by hand from docs/message_spec_en.md. A change here breaks every deployed peer."""
    msg = Twist()
    msg.linear.x, msg.linear.y, msg.linear.z = 1.0, -2.0, 0.5
    msg.angular.x, msg.angular.y, msg.angular.z = -0.0, 3.0, 0.1
    canonical = TwistAdapter().build_canonical_bytes(
        msg, topic_name='/t', source_id='s\u00e9', key_id='k', source_stamp_ns=0x0102030405060708,
        sequence=0x1112131415161718, ttl_ms=0x21222324,
    )
    assert canonical.hex() == ''.join((
        '01',
        '11000000', b'ros2_pqc.twist.v1'.hex(),
        '02000000', '2f74',
        '03000000', '73c3a9',
        '01000000', '6b',
        '0807060504030201',
        '1817161514131211',
        '24232221',
        '000000000000f03f', '00000000000000c0', '000000000000e03f',
        '0000000000000080', '0000000000000840', '9a9999999999b93f',
    ))


@pytest.mark.parametrize('scope, expected', [
    ('', '/cmd_vel/raw'), ('/', '/cmd_vel/raw'), ('/robot_a', '/robot_a/cmd_vel/raw'), ('robot_a/', '/robot_a/cmd_vel/raw'),
])
def test_scope_is_prefixed_to_the_signed_topic(scope, expected) -> None:
    assert scoped_topic_name(scope, '/cmd_vel/raw') == expected


def test_root_scope_keeps_relative_topic_names() -> None:
    assert scoped_topic_name('/', 'cmd_vel/raw') == 'cmd_vel/raw'


@pytest.mark.parametrize('field', ['x', 'y', 'z'])
@pytest.mark.parametrize('vector', ['linear', 'angular'])
@pytest.mark.parametrize('value', [float('nan'), float('inf'), float('-inf')])
def test_non_finite_components_are_detected(vector, field, value) -> None:
    msg = _twist()
    assert is_finite_twist(msg)
    setattr(getattr(msg, vector), field, value)
    assert not is_finite_twist(msg)


def test_replay_window_accepts_new_sequences_and_rejects_replays() -> None:
    window = ReplayWindow(window_size=3)

    assert window.check_and_update('source', 'key', 10)
    assert not window.check_and_update('source', 'key', 10)
    assert window.check_and_update('source', 'key', 11)
    assert window.check_and_update('source', 'key', 12)
    assert window.check_and_update('source', 'key', 13)
    assert not window.check_and_update('source', 'key', 9)


def test_replay_window_accepts_reordered_sequences_once() -> None:
    window = ReplayWindow(window_size=3)

    assert window.check_and_update('source', 'key', 12)
    assert window.check_and_update('source', 'key', 10)
    assert window.check_and_update('source', 'key', 11)
    assert not any(window.check_and_update('source', 'key', sequence) for sequence in range(13))
    assert window.check_and_update('source', 'key', 2**64 - 1)
    assert not any(window.check_and_update('source', 'key', sequence) for sequence in (10, 11, 12, 2**64 - 1))
    assert window.check_and_update('source', 'key', 2**64 - 3)


def test_replay_window_tracks_source_key_pairs_independently() -> None:
    window = ReplayWindow(window_size=3)

    assert window.check_and_update('source-a', 'key-a', 1)
    assert not window.check_and_update('source-a', 'key-a', 1)
    assert window.check_and_update('source-b', 'key-a', 1)
    assert window.check_and_update('source-a', 'key-b', 1)


def test_trust_store_loads_enabled_keys_and_rejects_disabled_or_unknown_keys(tmp_path: Path) -> None:
    enabled_key = tmp_path / 'enabled.pub'
    disabled_key = tmp_path / 'disabled.pub'
    enabled_key.write_bytes(b'enabled-public-key')
    disabled_key.write_bytes(b'disabled-public-key')

    trust_store_path = tmp_path / 'trust_store.yaml'
    trust_store_path.write_text(
        yaml.safe_dump(
            {
                'trusted_keys': [
                    {
                        'source_id': 'demo_source',
                        'key_id': 'enabled_key',
                        'sig_scheme': 'ML-DSA-44',
                        'public_key_path': enabled_key.name,
                        'enabled': True,
                    },
                    {
                        'source_id': 'demo_source',
                        'key_id': 'disabled_key',
                        'sig_scheme': 'ML-DSA-44',
                        'public_key_path': disabled_key.name,
                        'enabled': False,
                    },
                ]
            }
        ),
        encoding='utf-8',
    )

    store = TrustStore.from_file(trust_store_path)

    assert (
        store.get_public_key(
            source_id='demo_source',
            key_id='enabled_key',
            sig_scheme=SIG_SCHEME_ML_DSA_44,
        )
        == b'enabled-public-key'
    )
    assert (
        store.get_public_key(
            source_id='demo_source',
            key_id='disabled_key',
            sig_scheme=SIG_SCHEME_ML_DSA_44,
        )
        is None
    )
    assert (
        store.get_public_key(
            source_id='demo_source',
            key_id='missing_key',
            sig_scheme=SIG_SCHEME_ML_DSA_44,
        )
        is None
    )
