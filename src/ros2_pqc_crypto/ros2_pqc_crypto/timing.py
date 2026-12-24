"""Optional per-message stage timing. Disabled unless ROS2_PQC_TIMING_DIR is set.

When the variable is unset, ``attach_*`` returns before touching the node, so the
message path runs exactly the same code as without this module.

When it is set, the instance methods that delimit each stage are wrapped to read
``time.perf_counter_ns()`` before and after the original call. Arguments, return
values, exceptions and message contents are passed through unchanged. Records go
to a preallocated memory-mapped file, one file per role, so there is no per-message
system call and records survive an abrupt exit. Use an empty directory on tmpfs
(for example under /dev/shm) for every run.

The clock is CLOCK_MONOTONIC on Linux. Values from different processes can be
compared on the same kernel only, never across hosts.
"""
from __future__ import annotations

import mmap
import os
import struct
import time
from pathlib import Path
from typing import Callable, Optional

TIMING_DIR_ENV = 'ROS2_PQC_TIMING_DIR'
TIMING_CAPACITY_ENV = 'ROS2_PQC_TIMING_CAPACITY'
DEFAULT_CAPACITY = 65536

# ``count`` is 1 for a slot in use. ``tag`` copies command.linear.x, which the
# benchmark uses as the runner-side message number.
SIGNER_FIELDS = (
    'count', 'sequence', 'tag',
    'callback_begin', 'encode_begin', 'encode_end', 'sign_begin', 'sign_end',
    'publish_begin', 'publish_end', 'callback_end',
)
VERIFIER_FIELDS = (
    'count', 'sequence', 'tag',
    'callback_begin', 'key_begin', 'key_end', 'encode_begin', 'encode_end',
    'verify_begin', 'verify_end', 'publish_begin', 'publish_end',
    'event_begin', 'event_end', 'callback_end', 'result_code',
)


def _layout(fields: tuple) -> struct.Struct:
    codes = {'tag': 'd', 'sequence': 'Q'}  # sequence comes off the wire as uint64
    return struct.Struct('<' + ''.join(codes.get(name, 'q') for name in fields))


class _Recorder:
    def __init__(self, path: Path, fields: tuple) -> None:
        self._layout = _layout(fields)
        self._capacity = max(1, int(os.environ.get(TIMING_CAPACITY_ENV, DEFAULT_CAPACITY)))
        size = self._layout.size * self._capacity
        # 'x' refuses to reuse a file, so two processes cannot mix their records.
        with path.open('x+b') as handle:
            handle.write(bytes(size))
            handle.flush()
            self._map = mmap.mmap(handle.fileno(), size)
        self._values = [0] * len(fields)
        self._index = {name: position for position, name in enumerate(fields)}

    def clear(self) -> None:
        self._values[:] = [0] * len(self._values)

    def set(self, name: str, value) -> None:
        self._values[self._index[name]] = value

    def store(self, slot: int) -> None:
        if 0 <= slot < self._capacity:
            self._values[0] = 1
            self._layout.pack_into(self._map, slot * self._layout.size, *self._values)

    def wrap(self, target: object, method: str, stage: str, before: Optional[Callable] = None) -> None:
        original = getattr(target, method)
        values = self._values
        begin, end = self._index[f'{stage}_begin'], self._index[f'{stage}_end']
        clock = time.perf_counter_ns

        def timed(*args, **kwargs):
            if before is not None:
                before(*args, **kwargs)
            values[begin] = clock()
            try:
                return original(*args, **kwargs)
            finally:
                values[end] = clock()

        setattr(target, method, timed)


def read_records(path: str | Path, fields: tuple) -> list:
    layout = _layout(fields)
    data = Path(path).read_bytes()
    records = (dict(zip(fields, row)) for row in layout.iter_unpack(data))
    return [record for record in records if record['count']]


def attach_signer_timing(node) -> None:
    _attach(node, _attach_signer)


def attach_verifier_timing(node) -> None:
    _attach(node, _attach_verifier)


def attach_runner_timing(node) -> None:
    _attach(node, _attach_runner)


def _attach(node, attach: Callable) -> None:
    directory = os.environ.get(TIMING_DIR_ENV)
    if not directory:
        return
    try:
        attach(node, Path(directory))
    except Exception as exc:
        node.get_logger().warning(f'Stage timing is not active: {exc}')


def _attach_signer(node, directory: Path) -> None:
    if node._backend is None or node._private_key is None:
        raise RuntimeError('signer backend is not initialized')
    recorder = _Recorder(directory / 'signer.bin', SIGNER_FIELDS)
    # Slots are counted here: signer sequence numbers start at the current time and
    # are not contiguous, so they cannot serve as a file position.
    slot = [0]
    published = [False]

    def before_publish(_msg) -> None:
        # Stored before publish, so a reader that has seen the resulting message
        # can rely on the sign stage being present.
        recorder.store(slot[0])
        published[0] = True

    recorder.wrap(
        node._adapter, 'build_canonical_bytes', 'encode',
        before=lambda *_args, sequence, **_kwargs: recorder.set('sequence', sequence),
    )
    recorder.wrap(node._backend, 'sign', 'sign')
    recorder.wrap(node._publisher, 'publish', 'publish', before=before_publish)
    original = node._subscription.callback

    def callback(msg) -> None:
        begin = time.perf_counter_ns()
        recorder.clear()
        published[0] = False
        recorder.set('callback_begin', begin)
        recorder.set('tag', msg.linear.x)
        original(msg)
        if published[0]:
            recorder.set('callback_end', time.perf_counter_ns())
            recorder.store(slot[0])
            slot[0] += 1

    node._subscription.callback = callback


def _attach_verifier(node, directory: Path) -> None:
    if node._backend is None or node._trust_store is None:
        raise RuntimeError('verifier backend is not initialized')
    recorder = _Recorder(directory / 'verifier.bin', VERIFIER_FIELDS)
    slot = [0]

    recorder.wrap(node._trust_store, 'get_public_key', 'key')
    recorder.wrap(node._adapter, 'build_canonical_bytes', 'encode')
    recorder.wrap(node._backend, 'verify', 'verify')
    recorder.wrap(node._verified_publisher, 'publish', 'publish')
    recorder.wrap(
        node._event_publisher, 'publish', 'event',
        before=lambda event: recorder.set('result_code', event.result_code),
    )
    original = node._subscription.callback

    def callback(msg) -> None:
        begin = time.perf_counter_ns()
        recorder.clear()
        recorder.set('callback_begin', begin)
        recorder.set('sequence', msg.sequence)
        recorder.set('tag', msg.command.linear.x)
        original(msg)
        recorder.set('callback_end', time.perf_counter_ns())
        recorder.store(slot[0])
        slot[0] += 1

    node._subscription.callback = callback


def _attach_runner(node, directory: Path) -> None:
    """Fill the CSV ``sign_ns`` column from the signer's records (app_sig mode).

    Rows are matched by ``tag``, the runner's own command number.
    """
    if node._mode != 'app_sig':
        return
    layout = _layout(SIGNER_FIELDS)
    tag, begin, end = (SIGNER_FIELDS.index(name) for name in ('tag', 'sign_begin', 'sign_end'))
    original = node._write_result
    source: list = []
    durations: dict = {}
    position = [0]

    def sign_ns(command: int):
        if not source:
            with (directory / 'signer.bin').open('rb') as handle:
                source.append(mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ))
        while position[0] <= len(source[0]) - layout.size:
            record = layout.unpack_from(source[0], position[0])
            if not record[0]:
                break
            durations[record[tag]] = record[end] - record[begin]
            position[0] += layout.size
        return durations.pop(command, '')

    def write_result(**row) -> None:
        try:
            row['sign_ns'] = sign_ns(row['sequence'])
        except OSError:
            row['sign_ns'] = ''  # unknown is left blank, never reported as 0
        original(**row)

    node._write_result = write_result
