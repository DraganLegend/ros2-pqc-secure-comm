from types import SimpleNamespace

import pytest

from ros2_pqc_crypto import timing


class _Recorded:
    """Callable holder that returns its result and logs the arguments it saw."""

    def __init__(self, **results) -> None:
        self.calls = []
        for name, result in results.items():
            setattr(self, name, self._make(name, result))

    def _make(self, name, result):
        def method(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if isinstance(result, Exception):
                raise result
            return result
        return method


class _Logger:
    def __init__(self) -> None:
        self.warnings = []

    def warning(self, text) -> None:
        self.warnings.append(text)


def _signer(sign_result=b'sig'):
    node = SimpleNamespace(
        _adapter=_Recorded(build_canonical_bytes=b'canonical'),
        _backend=_Recorded(sign=sign_result),
        _publisher=_Recorded(publish=None),
        _private_key=b'k',
        _sequence=0,
        logger=_Logger(),
    )
    node.get_logger = lambda: node.logger

    def callback(msg):
        node._adapter.build_canonical_bytes(msg, sequence=node._sequence)
        node._backend.sign(b'k', b'd')
        node._publisher.publish('signed')
        node._sequence += 1

    node._subscription = SimpleNamespace(callback=callback)
    return node


def _verifier():
    node = SimpleNamespace(
        _trust_store=_Recorded(get_public_key=b'pk'),
        _adapter=_Recorded(build_canonical_bytes=b'canonical'),
        _backend=_Recorded(verify=True),
        _verified_publisher=_Recorded(publish=None),
        _event_publisher=_Recorded(publish=None),
        logger=_Logger(),
    )
    node.get_logger = lambda: node.logger

    def callback(msg):
        node._event_publisher.publish(SimpleNamespace(result_code=5))

    node._subscription = SimpleNamespace(callback=callback)
    return node


def _twist(x):
    return SimpleNamespace(linear=SimpleNamespace(x=x))


@pytest.mark.parametrize('value', [None, ''])
def test_disabled_timing_leaves_the_node_untouched(monkeypatch, value) -> None:
    monkeypatch.delenv(timing.TIMING_DIR_ENV, raising=False)
    if value is not None:
        monkeypatch.setenv(timing.TIMING_DIR_ENV, value)
    node = _signer()
    callback, sign, publish = node._subscription.callback, node._backend.sign, node._publisher.publish
    timing.attach_signer_timing(node)
    assert node._subscription.callback is callback
    assert node._backend.sign is sign
    assert node._publisher.publish is publish


def test_signer_records_ordered_stages_and_passes_calls_through(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(timing.TIMING_DIR_ENV, str(tmp_path))
    node = _signer()
    timing.attach_signer_timing(node)
    for x in (7.0, 8.0):
        node._subscription.callback(_twist(x))

    assert node._backend.calls == [('sign', (b'k', b'd'), {})] * 2
    assert node._publisher.calls == [('publish', ('signed',), {})] * 2
    records = timing.read_records(tmp_path / 'signer.bin', timing.SIGNER_FIELDS)
    assert [(r['sequence'], r['tag']) for r in records] == [(0, 7.0), (1, 8.0)]
    for record in records:
        stages = [record[name] for name in timing.SIGNER_FIELDS[3:]]
        assert stages == sorted(stages) and stages[0] > 0


def test_signer_records_survive_large_and_sparse_sequences(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(timing.TIMING_DIR_ENV, str(tmp_path))
    node = _signer()
    timing.attach_signer_timing(node)
    for sequence in (10**18, 10**18 + 5_000_000):
        node._sequence = sequence
        node._subscription.callback(_twist(1.0))
    records = timing.read_records(tmp_path / 'signer.bin', timing.SIGNER_FIELDS)
    assert [r['sequence'] for r in records] == [10**18, 10**18 + 5_000_000]


def test_failed_sign_still_raises_and_has_no_publish_stage(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(timing.TIMING_DIR_ENV, str(tmp_path))
    node = _signer(sign_result=ValueError('boom'))
    timing.attach_signer_timing(node)
    with pytest.raises(ValueError, match='boom'):
        node._subscription.callback(_twist(1.0))
    assert node._publisher.calls == []
    assert timing.read_records(tmp_path / 'signer.bin', timing.SIGNER_FIELDS) == []


def test_verifier_records_rejections_and_any_uint64_sequence(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(timing.TIMING_DIR_ENV, str(tmp_path))
    node = _verifier()
    timing.attach_verifier_timing(node)
    node._subscription.callback(SimpleNamespace(sequence=2**64 - 1, command=_twist(3.0)))
    (record,) = timing.read_records(tmp_path / 'verifier.bin', timing.VERIFIER_FIELDS)
    assert record['sequence'] == 2**64 - 1
    assert record['result_code'] == 5
    assert record['verify_begin'] == 0 and record['publish_begin'] == 0


def test_records_beyond_capacity_are_dropped_without_affecting_messages(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(timing.TIMING_DIR_ENV, str(tmp_path))
    monkeypatch.setenv(timing.TIMING_CAPACITY_ENV, '2')
    node = _signer()
    timing.attach_signer_timing(node)
    for _ in range(4):
        node._subscription.callback(_twist(0.0))
    assert len(node._publisher.calls) == 4
    assert len(timing.read_records(tmp_path / 'signer.bin', timing.SIGNER_FIELDS)) == 2


def test_unusable_directory_only_warns(monkeypatch, tmp_path) -> None:
    (tmp_path / 'signer.bin').write_bytes(b'from another run')
    monkeypatch.setenv(timing.TIMING_DIR_ENV, str(tmp_path))
    node = _signer()
    callback = node._subscription.callback
    timing.attach_signer_timing(node)
    assert node._subscription.callback is callback
    assert len(node.logger.warnings) == 1
    assert (tmp_path / 'signer.bin').read_bytes() == b'from another run'


def test_runner_gets_real_sign_ns_and_blank_when_unknown(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(timing.TIMING_DIR_ENV, str(tmp_path))
    rows = []
    runner = SimpleNamespace(_mode='app_sig', _write_result=lambda **row: rows.append(row))
    timing.attach_runner_timing(runner)
    runner._write_result(sequence=0, sign_ns=0)  # signer has not created its file

    node = _signer()
    timing.attach_signer_timing(node)
    node._subscription.callback(_twist(0.0))
    for sequence in (0, 1, 10**9):
        runner._write_result(sequence=sequence, sign_ns=0)
    (record,) = timing.read_records(tmp_path / 'signer.bin', timing.SIGNER_FIELDS)
    assert [row['sign_ns'] for row in rows] == ['', record['sign_end'] - record['sign_begin'], '', '']
