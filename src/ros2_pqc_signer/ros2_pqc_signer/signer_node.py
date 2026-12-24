from __future__ import annotations

import hashlib
import time

import rclpy
from geometry_msgs.msg import Twist
from rcl_interfaces.msg import SetParametersResult
from rclpy.clock import Clock, ClockType
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy

from ros2_pqc_crypto.constants import (
    HASH_SCHEME_SHA256,
    PAYLOAD_SCHEMA_TWIST_V1,
    PAYLOAD_VERSION_V1,
    SIG_SCHEME_ML_DSA_44,
)
from ros2_pqc_crypto.errors import KeyStoreError
from ros2_pqc_crypto.key_store import load_key_bytes, loose_permissions
from ros2_pqc_crypto.oqs_backend import ML_DSA_44_PRIVATE_KEY_BYTES, OqsMlDsa44Backend
from ros2_pqc_crypto.adapters import TwistAdapter, is_finite_twist, scoped_topic_name
from ros2_pqc_crypto.timing import attach_signer_timing
from ros2_pqc_interfaces.msg import SignedTwist


class SignerNode(Node):
    def __init__(self) -> None:
        super().__init__('ros2_pqc_signer')

        self.declare_parameter('source_id', 'demo_source')
        self.declare_parameter('key_id', 'demo_mldsa44_key_1')
        self.declare_parameter('private_key_path', 'keys/signer/mldsa44_private.key')
        self.declare_parameter('sig_scheme', SIG_SCHEME_ML_DSA_44)
        self.declare_parameter('hash_scheme', HASH_SCHEME_SHA256)
        self.declare_parameter('ttl_ms', 500)
        self.declare_parameter('topic_name', '/cmd_vel/raw')
        self.declare_parameter('command_scope', '')
        self.declare_parameter('payload_schema', PAYLOAD_SCHEMA_TWIST_V1)

        self._source_id = self.get_parameter('source_id').value
        self._key_id = self.get_parameter('key_id').value
        self._private_key_path = self.get_parameter('private_key_path').value
        self._sig_scheme = int(self.get_parameter('sig_scheme').value)
        self._hash_scheme = int(self.get_parameter('hash_scheme').value)
        self._ttl_ms = int(self.get_parameter('ttl_ms').value)
        self._topic_name = self.get_parameter('topic_name').value
        # Signer and verifier must agree on the scope; it defaults to the node namespace.
        self._signed_topic_name = scoped_topic_name(
            self.get_parameter('command_scope').value or self.get_namespace(), self._topic_name
        )
        payload_schema = self.get_parameter('payload_schema').value

        # Lower bound for the next sequence number; see _on_raw_twist.
        self._sequence = 0
        # DDS source time of the raw command being handled, set by RawStampExecutor.
        self._raw_stamp_ns = None
        self._adapter = TwistAdapter(
            payload_schema=payload_schema,
            payload_version=PAYLOAD_VERSION_V1,
        )

        self._private_key = None
        self._private_key_error = ''
        self._load_private_key()
        try:
            self._backend = OqsMlDsa44Backend()
        except Exception as exc:
            self._backend = None
            self.get_logger().error(f'Failed to initialize signer backend: {exc}')

        qos = QoSProfile(
            reliability=ReliabilityPolicy.RELIABLE,
            history=HistoryPolicy.KEEP_LAST,
            depth=10,
        )
        self._subscription = self.create_subscription(
            Twist,
            self._topic_name,
            self._on_raw_twist,
            qos,
        )
        self._publisher = self.create_publisher(SignedTwist, '/cmd_vel/signed', qos)
        # Besides retrying a missing key, this wakes an idle executor. rclpy may miss the
        # wake-up of a SIGTERM and would then wait for the next event before it exits.
        self._housekeeping_timer = self.create_timer(
            1.0, self._load_private_key, clock=Clock(clock_type=ClockType.STEADY_TIME)
        )
        self.add_on_set_parameters_callback(self._reject_parameter_changes)
        attach_signer_timing(self)

    @staticmethod
    def _reject_parameter_changes(_parameters) -> SetParametersResult:
        """Parameters are read once at startup; use_sim_time would also bypass the TTL."""
        return SetParametersResult(successful=False, reason='Parameters are fixed at startup; restart the node.')

    def _load_private_key(self) -> None:
        """Load the key once; until that works, nothing is signed and the next call retries."""
        if self._private_key is not None:
            return
        try:
            private_key = load_key_bytes(self._private_key_path)
            if len(private_key) != ML_DSA_44_PRIVATE_KEY_BYTES:
                raise KeyStoreError(
                    f'ML-DSA-44 private key must be {ML_DSA_44_PRIVATE_KEY_BYTES} bytes, got {len(private_key)}.'
                )
        except (OSError, KeyStoreError) as exc:
            if str(exc) != self._private_key_error:
                self._private_key_error = str(exc)
                self.get_logger().error(f'Failed to initialize signer key, not signing: {exc}')
            return
        self._private_key = private_key
        self.get_logger().info('Private key loaded.')
        warning = loose_permissions(self._private_key_path, 0o077)
        if warning:
            self.get_logger().warning(warning)

    def _on_raw_twist(self, msg: Twist) -> None:
        if self._backend is None or self._private_key is None:
            return
        if self._sig_scheme != SIG_SCHEME_ML_DSA_44 or self._hash_scheme != HASH_SCHEME_SHA256:
            self.get_logger().error(
                'Unsupported signer configuration; v1 only supports ML-DSA-44 with SHA-256.'
            )
            return

        if not is_finite_twist(msg):
            self.get_logger().error('Refusing to sign a command with NaN or infinity.', throttle_duration_sec=1.0)
            return

        raw_stamp_ns, self._raw_stamp_ns = self._raw_stamp_ns, None
        if not raw_stamp_ns:
            self.get_logger().warning(
                'Raw command has no source time; delay before signing is not checked.', once=True
            )
        elif (raw_age_ns := time.time_ns() - raw_stamp_ns) > self._ttl_ms * 1_000_000:
            self.get_logger().warning(
                f'Dropping raw command that waited {raw_age_ns / 1e6:.0f} ms before signing (ttl_ms={self._ttl_ms}), '
                'or the clock of its publisher is slow.',
                throttle_duration_sec=1.0,
            )
            return

        try:
            now = self.get_clock().now()
            source_stamp_ns = now.nanoseconds
            # Following the clock keeps the sequence increasing across signer restarts,
            # so a verifier that kept running does not reject the new session as replayed.
            sequence = max(self._sequence, source_stamp_ns)
            canonical_bytes = self._adapter.build_canonical_bytes(
                msg,
                topic_name=self._signed_topic_name,
                source_id=self._source_id,
                key_id=self._key_id,
                source_stamp_ns=source_stamp_ns,
                sequence=sequence,
                ttl_ms=self._ttl_ms,
            )
            payload_digest = hashlib.sha256(canonical_bytes).digest()
            signature = self._backend.sign(self._private_key, payload_digest)

            signed_msg = SignedTwist()
            signed_msg.header.stamp = now.to_msg()
            signed_msg.command = msg
            signed_msg.payload_version = self._adapter.payload_version
            signed_msg.payload_schema = self._adapter.payload_schema
            signed_msg.source_stamp = now.to_msg()
            signed_msg.sequence = sequence
            signed_msg.ttl_ms = self._ttl_ms
            signed_msg.source_id = self._source_id
            signed_msg.key_id = self._key_id
            signed_msg.sig_scheme = self._sig_scheme
            signed_msg.hash_scheme = self._hash_scheme
            signed_msg.payload_digest = list(payload_digest)
            signed_msg.signature = list(signature)

            self._publisher.publish(signed_msg)
            self._sequence = sequence + 1
        except Exception as exc:
            self.get_logger().error(f'Signing failed, dropping message: {exc}')


class RawStampExecutor(SingleThreadedExecutor):
    """Hand the signer the DDS source time of each raw command.

    rclpy in Humble discards the message info before calling subscription callbacks.
    With a single thread, the callback runs before the next message is taken.
    """

    def __init__(self, signer: SignerNode) -> None:
        super().__init__()
        self._signer = signer

    def _take_subscription(self, sub):
        if sub is not self._signer._subscription:
            return super()._take_subscription(sub)
        with sub.handle:
            taken = sub.handle.take_message(sub.msg_type, sub.raw)
        if taken is None:
            return None
        message, info = taken
        self._signer._raw_stamp_ns = info['source_timestamp']
        return message


def main(args=None) -> None:
    rclpy.init(args=args)
    node = SignerNode()
    try:
        rclpy.spin(node, executor=RawStampExecutor(node))
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
