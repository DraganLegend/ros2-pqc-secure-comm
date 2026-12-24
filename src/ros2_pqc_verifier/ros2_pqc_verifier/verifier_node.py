from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path

import rclpy
from geometry_msgs.msg import Twist
from rcl_interfaces.msg import SetParametersResult
from rclpy.clock import Clock, ClockType
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy

from ros2_pqc_crypto.adapters import TwistAdapter, is_finite_twist, scoped_topic_name
from ros2_pqc_crypto.constants import (
    HASH_SCHEME_SHA256,
    PAYLOAD_SCHEMA_TWIST_V1,
    PAYLOAD_VERSION_V1,
    RESULT_ALG_UNSUPPORTED,
    RESULT_DIGEST_MISMATCH,
    RESULT_EXPIRED,
    RESULT_INTERNAL_ERROR,
    RESULT_KEY_NOT_TRUSTED,
    RESULT_OK,
    RESULT_REPLAY,
    RESULT_SCHEMA_ERROR,
    RESULT_SIG_INVALID,
    SIG_SCHEME_ML_DSA_44,
)
from ros2_pqc_crypto.key_store import TrustStore
from ros2_pqc_crypto.oqs_backend import OqsMlDsa44Backend
from ros2_pqc_crypto.replay_window import ReplayWindow
from ros2_pqc_crypto.timing import attach_verifier_timing
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent


EVENT_ID_LIMIT = 256
EVENT_REASON_LIMIT = 1024
# Nanoseconds until the year 2286. The fixed width reveals a truncated file.
CLOCK_STATE_DIGITS = 19


def printable(text: str, limit: int) -> str:
    """Untrusted text made safe for events, terminals and logs."""
    if len(text) <= limit and text.isprintable():
        return text
    clipped = text if len(text) <= limit else text[:limit - 1] + '\u2026'
    return ''.join(char if char.isprintable() else '\ufffd' for char in clipped)


def stamp_is_valid(stamp) -> bool:
    """One instant has one representation; Time also allows nanosec >= 10**9 on the wire."""
    return stamp.sec >= 0 and stamp.nanosec < 1_000_000_000


def default_clock_state_path(output_topic: str) -> Path:
    """One file per verifier on this host. Topic names contain no dots."""
    home = Path(os.environ.get('ROS_HOME') or '~/.ros').expanduser()
    domain = os.environ.get('ROS_DOMAIN_ID') or '0'
    return home / 'ros2_pqc' / f'clock_state.{domain}{output_topic.replace("/", ".")}'


class VerifierNode(Node):
    def __init__(self) -> None:
        super().__init__('ros2_pqc_verifier')

        self.declare_parameter('trust_store_path', 'keys/trust/trust_store.yaml')
        self.declare_parameter('expected_payload_schema', PAYLOAD_SCHEMA_TWIST_V1)
        self.declare_parameter('expected_payload_version', PAYLOAD_VERSION_V1)
        self.declare_parameter('replay_window_size', 1)
        self.declare_parameter('topic_name', '/cmd_vel/raw')
        self.declare_parameter('command_scope', '')
        self.declare_parameter('max_future_skew_ms', 100)
        self.declare_parameter('clock_state_path', 'auto')
        self.declare_parameter('robot_id', '')
        self.declare_parameter('max_ttl_ms', 1000)

        self._trust_store_path = self.get_parameter('trust_store_path').value
        self._expected_payload_schema = self.get_parameter('expected_payload_schema').value
        self._expected_payload_version = int(self.get_parameter('expected_payload_version').value)
        self._topic_name = self.get_parameter('topic_name').value
        # Signer and verifier must agree on the scope; it defaults to the node namespace.
        self._signed_topic_name = scoped_topic_name(
            self.get_parameter('command_scope').value or self.get_namespace(), self._topic_name
        )

        # Every robot needs its own output, or each robot runs the commands of all others too.
        robot_id = self.get_parameter('robot_id').value or self.get_namespace()
        self._verified_topic_name = scoped_topic_name(robot_id, '/cmd_vel/verified')

        self._max_future_skew_ns = int(self.get_parameter('max_future_skew_ms').value) * 1_000_000
        if self._max_future_skew_ns < 0:
            raise ValueError('max_future_skew_ms must not be negative.')
        self._max_ttl_ms = int(self.get_parameter('max_ttl_ms').value)
        if self._max_ttl_ms <= 0:
            raise ValueError('max_ttl_ms must be positive.')
        # Commands stamped at or before this time are never accepted.
        self._not_before_ns = 0
        self._simulated_time = bool(self.get_parameter('use_sim_time').value)
        self._monotonic_ns = time.monotonic_ns
        self._clock_offset_ns = self.get_clock().now().nanoseconds - self._monotonic_ns()

        self._adapter = TwistAdapter(
            payload_schema=self._expected_payload_schema,
            payload_version=self._expected_payload_version,
        )
        replay_window_size = int(self.get_parameter('replay_window_size').value)
        self._replay_window = ReplayWindow(replay_window_size)
        if replay_window_size > 1:
            self.get_logger().warning(
                f'replay_window_size={replay_window_size} lets an older command run after a newer one; '
                'use 1 for velocity commands.'
            )

        # A store that is missing now is picked up by the periodic check once it exists.
        self._trust_store = TrustStore.unloaded(self._trust_store_path)
        self._trust_store_error = ''
        self._reload_trust_store()
        try:
            self._backend = OqsMlDsa44Backend()
        except Exception as exc:
            self._backend = None
            self.get_logger().error(f'Failed to initialize verifier backend: {exc}')

        secure_qos = QoSProfile(
            reliability=ReliabilityPolicy.RELIABLE,
            history=HistoryPolicy.KEEP_LAST,
            depth=10,
        )
        event_qos = QoSProfile(
            reliability=ReliabilityPolicy.RELIABLE,
            history=HistoryPolicy.KEEP_LAST,
            depth=100,
        )

        # A predecessor may have run commands stamped up to max_future_skew_ms ahead of
        # its clock. Wait that long, then refuse everything stamped before now, because
        # the replay state of the previous process is gone.
        self._not_before_ns = max(
            self.get_clock().now().nanoseconds + self._max_future_skew_ns, self._last_known_time_ns()
        )
        time.sleep(self._max_future_skew_ns / 1e9)

        self._subscription = self.create_subscription(
            SignedTwist,
            '/cmd_vel/signed',
            self._on_signed_twist,
            secure_qos,
        )
        self._verified_publisher = self.create_publisher(Twist, self._verified_topic_name, secure_qos)
        self._event_publisher = self.create_publisher(
            VerificationEvent,
            scoped_topic_name(robot_id, '/pqc/verify_event'),
            event_qos,
        )
        self._verified_publishers = 1
        # Wall and simulated time may stop or jump; the check must keep running.
        self._housekeeping_timer = self.create_timer(
            1.0, self._housekeeping, clock=Clock(clock_type=ClockType.STEADY_TIME)
        )
        self.add_on_set_parameters_callback(self._reject_parameter_changes)
        attach_verifier_timing(self)

    @staticmethod
    def _reject_parameter_changes(_parameters) -> SetParametersResult:
        """Parameters are read once at startup; use_sim_time would also bypass the TTL."""
        return SetParametersResult(successful=False, reason='Parameters are fixed at startup; restart the node.')

    def _housekeeping(self) -> None:
        self._reload_trust_store()
        self._check_verified_publishers()
        self._check_clock_step(self.get_clock().now().nanoseconds)
        self._save_clock_state()

    def _last_known_time_ns(self) -> int:
        """Time saved by an earlier run, to notice a clock that went back while stopped."""
        self._clock_writer = None
        self._clock_state_path = None
        path = self.get_parameter('clock_state_path').value
        if not path or (path == 'auto' and self._simulated_time):
            return 0  # simulated time restarts with every simulation
        try:
            self._clock_state_path = (
                default_clock_state_path(self._verified_topic_name) if path == 'auto' else Path(path).expanduser()
            )
            text = self._clock_state_path.read_text(encoding='ascii')
            if len(text) != CLOCK_STATE_DIGITS or not text.isdigit():
                raise ValueError(f'{self._clock_state_path} is damaged')
            saved_ns = int(text)
        except FileNotFoundError:
            return 0
        except (OSError, RuntimeError, ValueError) as exc:
            self.get_logger().error(f'Ignoring clock state, a clock that went back is not noticed: {exc}')
            return 0
        behind_ns = saved_ns - self.get_clock().now().nanoseconds
        if behind_ns > 0:
            self.get_logger().error(
                f'System clock is {behind_ns / 1e9:.3f} s behind the previous run; '
                'rejecting commands until it catches up. If the clock is right now and was wrong then, '
                f'see "Stops Caused by Clock Errors" in docs/threat_model_en.md before deleting {self._clock_state_path}.'
            )
        return saved_ns

    def _save_clock_state(self) -> None:
        if self._clock_state_path is None:
            return
        if self._clock_writer is not None and self._clock_writer.is_alive():
            self.get_logger().warning('Saving the clock state takes over 1 s.', throttle_duration_sec=60.0)
            return
        now_ns = max(self.get_clock().now().nanoseconds + self._max_future_skew_ns, self._not_before_ns)
        # fsync may take long on flash storage and must not delay commands.
        self._clock_writer = threading.Thread(target=self._write_clock_state, args=(now_ns,), daemon=True)
        self._clock_writer.start()

    def _write_clock_state(self, now_ns: int) -> None:
        temporary = self._clock_state_path.with_name(self._clock_state_path.name + '.tmp')
        try:
            temporary.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open('w', encoding='ascii') as handle:
                handle.write(str(now_ns).zfill(CLOCK_STATE_DIGITS))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._clock_state_path)
            # Without this, a power cut may bring back the previous file.
            directory = os.open(temporary.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError as exc:
            self.get_logger().error(f'Cannot save clock state: {exc}', throttle_duration_sec=60.0)

    def _check_verified_publishers(self) -> None:
        """Report a second verifier or a node that bypasses verification.

        Detection only: without DDS access control anyone can publish on this topic.
        """
        topic = self._verified_publisher.topic_name
        count = self.count_publishers(topic)
        if count > 1 and count != self._verified_publishers:
            self.get_logger().error(
                f'{count} publishers on {topic}; commands there may be duplicated or unverified. '
                'Robots that share a DDS domain each need their own robot_id.'
            )
        self._verified_publishers = count

    def _reload_trust_store(self) -> None:
        try:
            reloaded = self._trust_store.reload_if_changed()
        except Exception as exc:
            if str(exc) != self._trust_store_error:
                self._trust_store_error = str(exc)
                self.get_logger().error(f'Trust store is unusable, no key is trusted: {exc}')
            return
        self._trust_store_error = ''
        if reloaded:
            self.get_logger().info('Trust store loaded.')
            for warning in self._trust_store.permission_warnings():
                self.get_logger().warning(warning)

    def _check_clock_step(self, now_ns: int) -> None:
        """After a backward clock step, refuse everything signed before the step.

        Otherwise expired commands would look fresh again. Commands signed with the
        stepped clock resume once it passes the time it had already reached.
        """
        if self._simulated_time:
            return  # may pause or run at any rate
        monotonic_ns = self._monotonic_ns()
        offset_ns = now_ns - monotonic_ns
        if offset_ns < self._clock_offset_ns - self._max_future_skew_ns:
            # Commands accepted before the step were stamped up to the skew limit ahead.
            reached_ns = monotonic_ns + self._clock_offset_ns + self._max_future_skew_ns
            self._not_before_ns = max(self._not_before_ns, reached_ns)
            self.get_logger().error(
                f'System clock stepped back by {(self._clock_offset_ns - offset_ns) / 1e9:.3f} s; '
                'rejecting commands signed before the step.'
            )
            self._clock_offset_ns = offset_ns
        else:
            self._clock_offset_ns = max(self._clock_offset_ns, offset_ns)

    def _check_freshness(self, msg: SignedTwist, source_stamp_ns: int) -> tuple:
        """Time and replay rules for a correctly signed command. Returns (result_code, reason).

        Runs last, with its own clock reading, so time spent verifying counts as well.
        """
        now_ns = self.get_clock().now().nanoseconds
        self._check_clock_step(now_ns)
        age_ns = now_ns - source_stamp_ns
        ttl_ms = min(int(msg.ttl_ms), self._max_ttl_ms)
        if age_ns > ttl_ms * 1_000_000:
            return RESULT_EXPIRED, (
                f'Message age {age_ns} ns exceeds {ttl_ms} ms (ttl_ms={msg.ttl_ms}, max_ttl_ms={self._max_ttl_ms})'
            )
        if -age_ns > self._max_future_skew_ns:
            # Whoever recorded this command must not succeed once its time comes.
            self._replay_window.check_and_update(msg.source_id, msg.key_id, msg.sequence)
            self.get_logger().error(
                f'Clock of signer {msg.source_id}/{msg.key_id} is ahead by {-age_ns / 1e9:.3f} s, or the clock of '
                'this host is behind; check both. If the signer was ahead, restarting it after the correction '
                'needs a new key_id or has to wait that long.',
                throttle_duration_sec=10.0,
            )
            return RESULT_EXPIRED, f'source_stamp is {-age_ns} ns in the future'
        if source_stamp_ns <= self._not_before_ns:
            return RESULT_EXPIRED, 'Signed before this verifier was ready or before a backward clock step.'
        if not self._replay_window.check_and_update(msg.source_id, msg.key_id, msg.sequence):
            return RESULT_REPLAY, f'Replayed or stale sequence detected: {msg.sequence}'
        return RESULT_OK, ''

    def _on_signed_twist(self, msg: SignedTwist) -> None:
        start_ns = time.perf_counter_ns()
        now_ns = self.get_clock().now().nanoseconds
        source_stamp_ns = (int(msg.source_stamp.sec) * 1_000_000_000) + int(msg.source_stamp.nanosec)
        age_ns = max(0, now_ns - source_stamp_ns)

        result_code = RESULT_INTERNAL_ERROR
        reason = ''
        try:
            if msg.payload_version != PAYLOAD_VERSION_V1 or msg.payload_version != self._expected_payload_version:
                result_code = RESULT_SCHEMA_ERROR
                reason = f'Unsupported payload_version: {msg.payload_version}'
            elif msg.payload_schema != self._expected_payload_schema:
                result_code = RESULT_SCHEMA_ERROR
                reason = f'Unexpected payload_schema: {msg.payload_schema}'
            elif not stamp_is_valid(msg.source_stamp):
                result_code = RESULT_SCHEMA_ERROR
                reason = f'Invalid source_stamp: sec={msg.source_stamp.sec} nanosec={msg.source_stamp.nanosec}'
            elif not is_finite_twist(msg.command):
                result_code = RESULT_SCHEMA_ERROR
                reason = 'Command contains NaN or infinity.'
            elif msg.sig_scheme != SIG_SCHEME_ML_DSA_44 or msg.hash_scheme != HASH_SCHEME_SHA256:
                result_code = RESULT_ALG_UNSUPPORTED
                reason = (
                    f'Unsupported algorithms sig_scheme={msg.sig_scheme} '
                    f'hash_scheme={msg.hash_scheme}'
                )
            elif self._backend is None:
                result_code = RESULT_INTERNAL_ERROR
                reason = 'Verifier backend is not initialized.'
            else:
                public_key = self._trust_store.get_public_key(
                    source_id=msg.source_id,
                    key_id=msg.key_id,
                    sig_scheme=msg.sig_scheme,
                )
                if public_key is None:
                    result_code = RESULT_KEY_NOT_TRUSTED
                    reason = f'Key not trusted for source_id={msg.source_id}, key_id={msg.key_id}'
                else:
                    canonical_bytes = self._adapter.build_canonical_bytes(
                        msg.command,
                        topic_name=self._signed_topic_name,
                        source_id=msg.source_id,
                        key_id=msg.key_id,
                        source_stamp_ns=source_stamp_ns,
                        sequence=msg.sequence,
                        ttl_ms=msg.ttl_ms,
                    )
                    expected_digest = hashlib.sha256(canonical_bytes).digest()
                    if expected_digest != bytes(msg.payload_digest):
                        result_code = RESULT_DIGEST_MISMATCH
                        reason = 'payload_digest does not match recomputed SHA-256 digest.'
                    elif not self._backend.verify(public_key, expected_digest, bytes(msg.signature)):
                        result_code = RESULT_SIG_INVALID
                        reason = 'ML-DSA-44 signature verification failed.'
                    else:
                        result_code, reason = self._check_freshness(msg, source_stamp_ns)
                        if result_code == RESULT_OK:
                            self._verified_publisher.publish(msg.command)
        except Exception as exc:
            result_code = RESULT_INTERNAL_ERROR
            reason = f'Internal verification error: {exc}'

        verify_ns = time.perf_counter_ns() - start_ns

        event = VerificationEvent()
        event.header.stamp = self.get_clock().now().to_msg()
        event.ok = (result_code == RESULT_OK)
        event.result_code = result_code
        event.reason = printable(reason, EVENT_REASON_LIMIT)
        event.source_id = printable(msg.source_id, EVENT_ID_LIMIT)
        event.key_id = printable(msg.key_id, EVENT_ID_LIMIT)
        event.sequence = msg.sequence
        event.verify_ns = verify_ns
        event.age_ns = age_ns
        self._event_publisher.publish(event)


def main(args=None) -> None:
    rclpy.init(args=args)
    node = VerifierNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
