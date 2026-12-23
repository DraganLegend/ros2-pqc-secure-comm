from __future__ import annotations

import time
from uuid import uuid4

import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
from rcl_interfaces.msg import ParameterDescriptor
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy

from ros2_pqc_bench.csv_writer import BenchmarkCsvWriter
from ros2_pqc_crypto.timing import attach_runner_timing
from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent

# Consecutive probes that must complete the whole path before measuring starts.
READY_PROBES = 5


class LatencyRunner(Node):
    def __init__(self) -> None:
        super().__init__('pqc_latency_runner')

        dynamic = ParameterDescriptor(dynamic_typing=True)
        self.declare_parameter('mode', 'app_sig', dynamic)
        self.declare_parameter('count', 100, dynamic)
        self.declare_parameter('rate_hz', 20.0, dynamic)
        self.declare_parameter('output_csv', '/tmp/ros2_pqc_benchmark.csv', dynamic)
        self.declare_parameter('raw_topic', '/cmd_vel/raw', dynamic)
        self.declare_parameter('verified_topic', '/cmd_vel/verified', dynamic)
        self.declare_parameter('event_topic', '/pqc/verify_event', dynamic)
        self.declare_parameter('signed_topic', '/cmd_vel/signed', dynamic)
        self.declare_parameter('ready_timeout_s', 30.0, dynamic)
        self.declare_parameter('loss_timeout_s', 5.0, dynamic)

        self._mode = str(self.get_parameter('mode').value)
        if self._mode not in ('plain', 'app_sig'):
            raise ValueError('mode must be "plain" or "app_sig"')

        self._count = max(1, int(self.get_parameter('count').value))
        self._rate_hz = max(0.1, float(self.get_parameter('rate_hz').value))
        self._raw_topic = str(self.get_parameter('raw_topic').value)
        self._verified_topic = str(self.get_parameter('verified_topic').value)
        self._event_topic = str(self.get_parameter('event_topic').value)
        self._signed_topic = str(self.get_parameter('signed_topic').value)
        self._ready_timeout_s = float(self.get_parameter('ready_timeout_s').value)
        self._loss_timeout_s = float(self.get_parameter('loss_timeout_s').value)
        self._run_id = uuid4().hex[:12]
        self._writer = BenchmarkCsvWriter(str(self.get_parameter('output_csv').value))

        qos = QoSProfile(
            reliability=ReliabilityPolicy.RELIABLE,
            history=HistoryPolicy.KEEP_LAST,
            depth=100,
        )

        self._publisher = self.create_publisher(Twist, self._raw_topic, qos)
        # The runner numbers its commands in linear.x: 0, 1, ... for measured commands and
        # -1, -2, ... for probes. The signer's own sequence only links events to commands.
        self._sent_perf_ns: dict[int, int] = {}
        self._received_perf_ns: dict[int, int] = {}
        self._command_by_sequence: dict[int, int] = {}
        self._unmatched_events: dict[int, VerificationEvent] = {}
        self._event_by_command: dict[int, VerificationEvent] = {}
        self._probes = 0
        self._answered_probes: set[int] = set()
        self._published = 0
        self._recorded = 0
        self._started_s = time.monotonic()
        self._last_publish_s = 0.0
        self.done = False
        self.failed = False

        if self._mode == 'plain':
            self._plain_sub = self.create_subscription(Twist, self._raw_topic, self._on_plain_echo, qos)
        else:
            self._signed_sub = self.create_subscription(SignedTwist, self._signed_topic, self._on_signed, qos)
            self._verified_sub = self.create_subscription(Twist, self._verified_topic, self._on_verified, qos)
            self._event_sub = self.create_subscription(
                VerificationEvent,
                self._event_topic,
                self._on_verify_event,
                qos,
            )

        attach_runner_timing(self)
        self._timer = self.create_timer(1.0 / self._rate_hz, self._on_timer)
        self.get_logger().info(
            f'Benchmark started: mode={self._mode}, count={self._count}, output={self._writer.output_path}'
        )

    def _on_timer(self) -> None:
        if self._published == 0 and not self._path_ready():
            if time.monotonic() - self._started_s > self._ready_timeout_s:
                self.get_logger().error(
                    f'No complete path after {self._ready_timeout_s:g} s and {self._probes} probes; giving up.'
                )
                self._finish(failed=True)
                return
            self._probes += 1
            self._publish(-self._probes)
            return

        if self._published < self._count:
            if self._published == 0:
                self.get_logger().info(
                    f'Path ready after {time.monotonic() - self._started_s:.2f} s; '
                    f'{len(self._answered_probes)}/{self._probes} startup probes answered, not in the CSV.'
                )
            self._publish(self._published)
            self._published += 1
        elif time.monotonic() - self._last_publish_s > self._loss_timeout_s:
            self._finish()

    def _path_ready(self) -> bool:
        """The newest answered probes are consecutive, and at most one is still on its way."""
        newest = max(self._answered_probes, default=0)
        return newest >= max(self._probes - 1, READY_PROBES) and all(
            number in self._answered_probes for number in range(newest - READY_PROBES + 1, newest + 1)
        )

    def _publish(self, command: int) -> None:
        msg = Twist()
        msg.linear.x = float(command)
        msg.angular.z = 0.1
        self._last_publish_s = time.monotonic()
        self._sent_perf_ns[command] = time.perf_counter_ns()
        self._publisher.publish(msg)

    def _on_plain_echo(self, msg: Twist) -> None:
        self._received_perf_ns[int(msg.linear.x)] = time.perf_counter_ns()
        self._complete(int(msg.linear.x))

    def _on_verified(self, msg: Twist) -> None:
        self._received_perf_ns[int(msg.linear.x)] = time.perf_counter_ns()
        self._complete(int(msg.linear.x))

    def _on_signed(self, msg: SignedTwist) -> None:
        self._command_by_sequence[int(msg.sequence)] = int(msg.command.linear.x)
        self._match_event(int(msg.sequence))

    def _on_verify_event(self, msg: VerificationEvent) -> None:
        self._unmatched_events[int(msg.sequence)] = msg
        self._match_event(int(msg.sequence))

    def _match_event(self, sequence: int) -> None:
        """Signed messages and events arrive on separate topics, in either order."""
        if sequence in self._unmatched_events and sequence in self._command_by_sequence:
            command = self._command_by_sequence.pop(sequence)
            self._event_by_command[command] = self._unmatched_events.pop(sequence)
            self._complete(command)

    def _complete(self, command: int) -> None:
        """Record a command once everything known about it has arrived."""
        sent_ns = self._sent_perf_ns.get(command)
        received_ns = self._received_perf_ns.get(command)
        if sent_ns is None:
            return
        if self._mode == 'plain':
            event, accepted = None, True
        else:
            event = self._event_by_command.get(command)
            if event is None:
                return
            accepted = bool(event.ok)
        if accepted and received_ns is None:
            return

        del self._sent_perf_ns[command]
        if command < 0:
            if accepted:
                self._answered_probes.add(-command)
            return
        self._write_result(
            sequence=command,
            # SignedTwist does not carry signer processing duration in v1, so this is 0
            # unless stage timing is enabled (see ros2_pqc_crypto.timing).
            sign_ns=0,
            verify_ns=int(event.verify_ns) if event else 0,
            age_ns=int(event.age_ns) if event else 0,
            e2e_ns=received_ns - sent_ns if accepted else 0,
            result_code=int(event.result_code) if event else 0,
        )

    def _finish(self, *, failed: bool = False) -> None:
        self._timer.cancel()
        self._writer.close()
        self.done = True
        self.failed = failed
        self.get_logger().info(
            f'Benchmark complete: sent={self._published} recorded={self._recorded} '
            f'lost={self._published - self._recorded} output={self._writer.output_path}'
        )

    def _write_result(
        self,
        *,
        sequence: int,
        sign_ns: int,
        verify_ns: int,
        age_ns: int,
        e2e_ns: int,
        result_code: int,
    ) -> None:
        self._writer.write_row(
            {
                'run_id': self._run_id,
                'mode': self._mode,
                'sequence': sequence,
                'sign_ns': sign_ns,
                'verify_ns': verify_ns,
                'age_ns': age_ns,
                'e2e_ns': e2e_ns,
                'result_code': result_code,
            }
        )
        self._recorded += 1
        if self._recorded >= self._count:
            self._finish()


def main(args=None) -> int:
    rclpy.init(args=args)
    node = LatencyRunner()
    try:
        while rclpy.ok() and not node.done:
            rclpy.spin_once(node, timeout_sec=0.1)
    finally:
        if not node.done:
            node._writer.close()
        node.destroy_node()
        rclpy.shutdown()
    return 1 if node.failed else 0
