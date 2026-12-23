"""逐項因果檢查用的最小修補（拋棄式，不是修正建議）。

每一組只改一個成因，套在容器內的產品副本。測試應只因該成因而轉為通過，才能說失敗是它造成的。
格式：名稱: (目標測試的 P1 編號, [(檔案, 原文, 新文), ...])。原文必須恰好出現一次，除非標示次數。
"""
C, V, SG, B = ('src/ros2_pqc_crypto/ros2_pqc_crypto/', 'src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py',
               'src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py', 'src/ros2_pqc_bench/ros2_pqc_bench/latency_runner.py')
KS, OQ, RW, GK, LA = C + 'key_store.py', C + 'oqs_backend.py', C + 'replay_window.py', C + 'generate_demo_keys.py', 'src/ros2_pqc_bringup/launch/app_sig.launch.py'
TTL = 'elif age_ns > int(msg.ttl_ms) * 1_000_000:'
SPIN = '    except KeyboardInterrupt:\n'
REFUSE = ("\n        from rcl_interfaces.msg import SetParametersResult\n        self._up = False\n"
          "        self.add_on_set_parameters_callback(lambda ps: SetParametersResult(successful=not (self._up and any(p.name == '{}' for p in ps))))")
VI, SI = "super().__init__('ros2_pqc_verifier')", "super().__init__('ros2_pqc_signer')"
VE = "            '/pqc/verify_event',\n            event_qos,\n        )\n"
SE = "self._publisher = self.create_publisher(SignedTwist, '/cmd_vel/signed', qos)\n"
UP = '        self._up = True\n'
CLEAN = "''.join(c if c.isprintable() else '?' for c in {}[:256])"
WAIT = ("    def _publish_one(self) -> None:\n", "    def _publish_one(self) -> None:\n"
        "        if not self._published:\n"
        "            ok = self.count_subscribers(self._raw_topic) and self._publisher.get_subscription_count() and self.count_publishers(self._event_topic)\n"
        "            self._settle = getattr(self, '_settle', 0) + 1 if ok else 0\n            if self._settle < 40:\n                return\n")
START = [(V, VI, VI + '\n        self._start_ns = time.time_ns()'), (V, TTL, TTL[:-1] + ' or source_stamp_ns < self._start_ns:')]

FIXES = {
    '02_seq_from_time': ('02', [(SG, 'self._sequence = 0', 'self._sequence = __import__("time").time_ns()')]),
    '03_reject_future': ('03', [(V, TTL, TTL[:-1] + ' or source_stamp_ns - now_ns > 100_000_000:')]),
    '04_refuse_sim_time': ('04', [(V, VI, VI + REFUSE.format('use_sim_time')), (V, VE, VE + UP),
                                  (SG, SI, SI + REFUSE.format('use_sim_time')), (SG, SE, SE + UP)]),
    '05_strict_order': ('05', [(RW, 'if sequence <= cutoff:', 'if sequence <= state.highest_sequence_seen:')]),
    '06_bind_namespace': ('06', [(V, 'topic_name=self._topic_name,', 'topic_name=self.get_namespace() + self._topic_name,'),
                                 (SG, 'topic_name=self._topic_name,', 'topic_name=self.get_namespace() + self._topic_name,')]),
    '07_reject_before_start': ('07', START),
    '08_reject_before_start': ('08', START),
    '09_reload_and_refuse': ('09', [(V, VI, VI + REFUSE.format('trust_store_path')), (V, VE, VE + UP),
                                    (V, 'public_key = self._trust_store.get_public_key(',
                                     'self._trust_store = TrustStore.from_file(self._trust_store_path)\n                public_key = self._trust_store.get_public_key(')]),
    '10_bool_only': ('10', [(KS, "enabled = bool(entry.get('enabled', False))", "enabled = entry.get('enabled', False) is True")]),
    '11_strict_entries': ('11', [(KS, '            if not source_id or not key_id:\n',
                                  "            if (source_id, key_id) in keys or set(entry) - {'source_id', 'key_id', 'sig_scheme', 'public_key_path', 'enabled'}:\n"
                                  "                raise KeyStoreError('ambiguous entry')\n            if not source_id or not key_id:\n")]),
    '12_length_and_pin': ('12', [(OQ, '        with oqs.Signature(self.algorithm_name) as verifier:',
                                  '        if len(public_key) != 1312:\n            return False\n        with oqs.Signature(self.algorithm_name) as verifier:'),
                                 ('Dockerfile', '    cd liboqs-python && \\', '    cd liboqs-python && git checkout 7a788e3 && \\')]),
    '13_create_0600': ('13', [(GK, '    private_key_path.write_bytes(private_key)\n',
                               '    import os\n    with os.fdopen(os.open(private_key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as fh:\n        fh.write(private_key)\n')]),
    '14_gitignore': ('14', [('.gitignore', 'src/keys/trust/*.pem\n', 'src/keys/trust/*.pem\n*.key\n*.key.*\n')]),
    '17_wait_for_match': ('17', [(B, *WAIT)]),
    '18_monotonic_e2e': ('18', [(B, 'e2e_ns=int(msg.age_ns) if msg.ok else 0,', 'e2e_ns=time.perf_counter_ns() - sent_ns if msg.ok else 0,')]),
    '19_deadline': ('19', [(B, '            self._timer.cancel()\n', "            self._timer.cancel()\n            self._late = self.create_timer(3.0, lambda: setattr(self, 'done', True))\n")]),
    '20_map_command': ('20', [
        (B, 'from ros2_pqc_interfaces.msg import VerificationEvent', 'from ros2_pqc_interfaces.msg import SignedTwist, VerificationEvent'),
        (B, '            self._event_sub = self.create_subscription(',
         "            self._cmd, self._wait = {}, {}\n            self._signed_sub = self.create_subscription(SignedTwist, '/cmd_vel/signed', self._on_signed, qos)\n"
         '            self._event_sub = self.create_subscription('),
        (B, '    def _on_verify_event(self, msg: VerificationEvent) -> None:\n        sequence = int(msg.sequence)\n',
         '    def _on_signed(self, msg) -> None:\n        self._cmd[msg.sequence] = int(msg.command.linear.x)\n'
         '        if msg.sequence in self._wait:\n            self._on_verify_event(self._wait.pop(msg.sequence))\n\n'
         '    def _on_verify_event(self, msg: VerificationEvent) -> None:\n        if msg.sequence not in self._cmd:\n'
         '            self._wait[msg.sequence] = msg\n            return\n        sequence = self._cmd[msg.sequence]\n')]),
    '21_count_lost': ('21', [('scripts/run_and_plot_benchmark.py', '        summary = build_summary(plain, app_sig)\n',
                              "        summary = build_summary(plain, app_sig)\n        summary.loc[1, 'success_rate'] = float((app_sig['result_code'] == 0).sum()) / args.count * 100\n")]),
    '22_finite_only': ('22', [(V, 'if msg.payload_version != PAYLOAD_VERSION_V1 or',
                               'if not all(__import__("math").isfinite(getattr(p, a)) for p in (msg.command.linear, msg.command.angular) for a in "xyz") or msg.payload_version != PAYLOAD_VERSION_V1 or')]),
    '25_cap_ttl': ('25', [(V, TTL, 'elif age_ns > min(int(msg.ttl_ms), 60_000) * 1_000_000:')]),
    '26_check_at_publish': ('26', [(V, TTL, 'elif self.get_clock().now().nanoseconds - source_stamp_ns > int(msg.ttl_ms) * 1_000_000:')]),
    '27_refuse_ttl_change': ('27', [(SG, SI, SI + REFUSE.format('ttl_ms')), (SG, SE, SE + UP)]),
    '28_second_exits': ('28', [(V, '    node = VerifierNode()\n', "    node = VerifierNode()\n    time.sleep(1.5)\n    if node.count_publishers('/cmd_vel/verified') > 1:\n        raise SystemExit(4)\n")]),
    '30_exit_on_init_failure': ('30', [(V, "self.get_logger().error(f'Failed to initialize verifier backend: {exc}')", "self.get_logger().error(f'Failed to initialize verifier backend: {exc}'); raise SystemExit(3)"),
                                       (SG, "self.get_logger().error(f'Failed to initialize signer backend: {exc}')", "self.get_logger().error(f'Failed to initialize signer backend: {exc}'); raise SystemExit(3)")]),
    '31_respawn': ('31', [(LA, "name='ros2_pqc_signer',", "name='ros2_pqc_signer', respawn=True,")]),
    '32_normalised_stamp': ('32', [(V, 'if msg.payload_version != PAYLOAD_VERSION_V1 or', 'if msg.source_stamp.nanosec >= 10**9 or msg.payload_version != PAYLOAD_VERSION_V1 or')]),
    '33_document_header': ('33', [('docs/message_spec_zh.md', '- `command`: 被保護的', '- `header`: 不在簽章範圍\n- `command`: 被保護的')]),
    '34_negative_stamp': ('34', [(V, 'if msg.payload_version != PAYLOAD_VERSION_V1 or', 'if msg.source_stamp.sec < 0 or msg.payload_version != PAYLOAD_VERSION_V1 or')]),
    '35_clean_strings': ('35', [(V, 'event.reason = reason', 'event.reason = ' + CLEAN.format('reason')),
                                (V, 'event.source_id = msg.source_id', 'event.source_id = ' + CLEAN.format('msg.source_id')),
                                (V, 'event.key_id = msg.key_id', 'event.key_id = ' + CLEAN.format('msg.key_id'))]),
    '36_warn_mode': ('36', [(V, '            self._trust_store = TrustStore.from_file(self._trust_store_path)\n',
                             "            self._trust_store = TrustStore.from_file(self._trust_store_path)\n            if __import__('os').stat(self._trust_store_path).st_mode & 0o022:\n                self.get_logger().warning('loose mode')\n"),
                            (SG, '            self._private_key = load_key_bytes(self._private_key_path)\n',
                             "            self._private_key = load_key_bytes(self._private_key_path)\n            if __import__('os').stat(self._private_key_path).st_mode & 0o077:\n                self.get_logger().warning('loose mode')\n")]),
    '37_keep_and_atomic': ('37', [(GK, '    public_key_path.write_bytes(public_key)\n',
                                   "    import os\n    old = yaml.safe_load(trust_store_path.read_text()) if trust_store_path.exists() else {'trusted_keys': []}\n"
                                   "    tmp = public_key_path.with_suffix('.tmp')\n    tmp.write_bytes(public_key)\n    os.replace(tmp, public_key_path)\n"),
                                  (GK, "    trust_store_path.write_text(", "    trust_store['trusted_keys'] += [e for e in old['trusted_keys'] if (e['source_id'], e['key_id']) != (source_id, key_id)]\n    trust_store_path.write_text(")]),
    '38_incremental_prune': ('38', [(RW, '        state.accepted_sequences.add(sequence)\n', '        previous = state.highest_sequence_seen\n        state.accepted_sequences.add(sequence)\n'),
                                    (RW, '        state.accepted_sequences = {\n            accepted for accepted in state.accepted_sequences if accepted > cutoff\n        }\n',
                                     '        for old in range(max(0, previous - self._window_size + 1), cutoff + 1):\n            state.accepted_sequences.discard(old)\n')]),
    '39_golden_vector': ('39', [('src/ros2_pqc_crypto/test/test_crypto_core.py', 'def test_replay_window_accepts_new',
                                 "def test_vector():\n    import struct\n    s = lambda v: len(v).to_bytes(4, 'little') + v\n"
                                 "    assert _canonical(TwistAdapter(), _twist()) == b'\\x01' + s(b'ros2_pqc.twist.v1') + s(b'/cmd_vel/raw') + s(b'demo_source') + s(b'demo_key') \\\n"
                                 "        + struct.pack('<QQI6d', 123456789, 1, 250, 1, 0, 0, 0, 0, .1)\n\n\ndef test_replay_window_accepts_new")]),
    '40_clean_sigterm': ('40', [(f, SPIN, "    except (KeyboardInterrupt, __import__('rclpy.executors').executors.ExternalShutdownException):\n") for f in (V, SG)]),
}
