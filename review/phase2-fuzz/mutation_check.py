"""突變檢查：在 /tmp 的產品副本植入一個錯誤，確認測試會失敗。不修改 /src 與 /ros2_ws。
用法：mutation_check.py SHARD/SHARDS [名稱片段]。每個突變體跑四種工具：property（canonical 與 verifier）、
coverage 引導 fuzz（三個 target）、真實節點 property、真實節點 CDR fuzz。"""
import os, shutil, subprocess, sys, tempfile

HERE, WS = os.path.dirname(os.path.abspath(__file__)), '/ros2_ws/src'
A, V, W, K = 'adapters/twist_adapter.py', 'verifier_node.py', 'replay_window.py', 'key_store.py'
NOSIG = ("elif not self._backend.verify(public_key, expected_digest, bytes(msg.signature)):", "elif False:")
MUTANTS = [
    ('控制組：不改', None, '', ''),
    ('編碼：ttl_ms 不納入', A, "struct.pack('<I', ttl_ms)", "b''"),
    ('編碼：topic_name 不納入', A, "_pack_string(topic_name)", "b''"),
    ('編碼：angular.y 重複取 angular.x', A, "float(command_msg.angular.y)", "float(command_msg.angular.x)"),
    ('編碼：sequence 截成 32 bits', A, "struct.pack('<Q', sequence)", "struct.pack('<Q', sequence & 0xFFFFFFFF)"),
    ('編碼：linear.z 降為 float32', A, "struct.pack('<d', float(command_msg.linear.z))",
     "struct.pack('<d', __import__('numpy').float32(command_msg.linear.z))"),
    ('編碼：-0.0 正規化成 0.0', A, "float(command_msg.linear.x))", "float(command_msg.linear.x) + 0.0)"),
    ('編碼：字串不加長度', A, "struct.pack('<I', len(encoded)) + encoded", "encoded"),
    ('編碼：長度用字元數', A, "len(encoded)", "len(value)"),
    ('編碼：字串以 replace 容錯', A, "value.encode('utf-8')", "value.encode('utf-8', 'replace')"),
    ('驗證：略過 payload_version', V, "if msg.payload_version != PAYLOAD_VERSION_V1 or msg.payload_version != self._expected_payload_version:", "if False:"),
    ('驗證：略過 hash_scheme', V, " or msg.hash_scheme != HASH_SCHEME_SHA256", ""),
    ('驗證：略過 digest 比對', V, "if expected_digest != bytes(msg.payload_digest):", "if False:"),
    ('驗證：digest 只比前 16 bytes', V, "if expected_digest != bytes(msg.payload_digest):", "if expected_digest[:16] != bytes(msg.payload_digest)[:16]:"),
    ('驗證：略過簽章', V, *NOSIG),
    ('驗證：對訊息附的 digest 驗章且不比對', V, "if expected_digest != bytes(msg.payload_digest):",
     "if self._backend.verify(public_key, bytes(msg.payload_digest), bytes(msg.signature)) and False:"),
    ('驗證：TTL 用 >=', V, "if age_ns > ttl_ms *", "if age_ns >= ttl_ms *"),
    ('驗證：TTL 單位錯 1000 倍', V, "if age_ns > ttl_ms * 1_000_000:", "if age_ns > ttl_ms * 1_000_000_000:"),
    ('驗證：過期訊息也推進視窗', V, "if age_ns > ttl_ms * 1_000_000:",
     "if age_ns > ttl_ms * 1_000_000 and (self._replay_window.check_and_update(msg.source_id, msg.key_id, msg.sequence) or True):"),
    ('驗證：簽章錯誤也推進視窗', V, NOSIG[0],
     "elif not self._backend.verify(public_key, expected_digest, bytes(msg.signature)) and (self._replay_window.check_and_update(msg.source_id, msg.key_id, msg.sequence) or True):"),
    ('驗證：重放也發佈', V, "return RESULT_REPLAY,", "return self._verified_publisher.publish(msg.command) or RESULT_REPLAY,"),
    ('驗證：例外不攔截', V, "except Exception as exc:\n            result_code", "except ZeroDivisionError as exc:\n            result_code"),
    ('視窗：下界差一', W, "if sequence <= cutoff:", "if sequence < cutoff:"),
    ('視窗：不分 key_id', W, "setdefault((source_id, key_id)", "setdefault((source_id, '')"),
    ('視窗：過舊序號放行', W, "if sequence <= cutoff:\n                return False", "if sequence <= cutoff:\n                return True"),
    ('視窗：最高序號改記最後一筆', W, "if sequence > state.highest_sequence_seen:", "if True:"),
    ('修復：不檢查未來時間戳', V, "if -age_ns > self._max_future_skew_ns:", "if False:"),
    ('修復：未來時間戳用 >=', V, "if -age_ns > self", "if -age_ns >= self"),
    ('修復：不檢查就緒時刻', V, "if source_stamp_ns <= self._not_before_ns:", "if False:"),
    ('修復：就緒時刻用 <', V, "source_stamp_ns <= self._not_before_ns", "source_stamp_ns < self._not_before_ns"),
    ('修復：不偵測時鐘倒退', V, "if offset_ns < self._clock_offset_ns - self._max_future_skew_ns:", "if False:"),
    ('修復：未來命令不用掉序號', V, "            self._replay_window.check_and_update(msg.source_id, msg.key_id, msg.sequence)\n", ""),
    ('修復：倒退門檻漏算 signer 領先量', V, "+ self._clock_offset_ns + self._max_future_skew_ns", "+ self._clock_offset_ns"),
    ('修復：不拒絕 NaN/Inf', V, "elif not is_finite_twist(msg.command):", "elif False:"),
    ('修復：預設視窗改回 64', V, "'replay_window_size', 1)", "'replay_window_size', 64)"),
    ('修復：不設 TTL 上限', V, "min(int(msg.ttl_ms), self._max_ttl_ms)", "int(msg.ttl_ms)"),
    ('修復：驗章時間不計入 age', V, "result_code, reason = self._check_freshness(", "self.get_clock().ns = now_ns; result_code, reason = self._check_freshness("),
    ('修復：不檢查 nanosec 範圍', V, "stamp.sec >= 0 and stamp.nanosec < 1_000_000_000", "stamp.sec >= 0"),
    ('修復：nanosec 用 <=', V, "stamp.nanosec < 1_000_000_000", "stamp.nanosec <= 1_000_000_000"),
    ('修復：事件名稱不清理', V, "event.source_id = printable(msg.source_id, EVENT_ID_LIMIT)", "event.source_id = msg.source_id"),
    ('修復：事件 reason 不清理', V, "printable(reason, EVENT_REASON_LIMIT)", "reason"),
    ('視窗：不記錄已接受的序號', W, "state.slots[slot] = sequence", "pass"),
    ('視窗：每次只記一格', W, "slot = sequence % self._window_size", "slot = 0"),
    ('一對多：命令輸出忽略 robot_id', V, "scoped_topic_name(robot_id, '/cmd_vel/verified')", "'/cmd_vel/verified'"),
    ('一對多：事件輸出忽略 robot_id', V, "scoped_topic_name(robot_id, '/pqc/verify_event')", "'/pqc/verify_event'"),
    ('trust store：忽略 enabled', K, "or not entry.enabled ", ""),
]


def main():
    shard, shards = map(int, sys.argv[1].split('/'))
    failed = 0
    for i, (name, file, old, new) in enumerate(MUTANTS):
        if i % shards != shard or (len(sys.argv) > 2 and sys.argv[2] not in name):
            continue
        root = tempfile.mkdtemp(prefix=f'mut{i}_')
        for pkg in ('ros2_pqc_crypto', 'ros2_pqc_verifier'):
            shutil.copytree(f'{WS}/{pkg}/{pkg}', f'{root}/{pkg}')
        if file:
            path = f'{root}/{"ros2_pqc_verifier" if file == V else "ros2_pqc_crypto"}/{file}'
            text = open(path).read()
            n = text.count(old)
            assert n >= 1, name
            open(path, 'w').write(text.replace(old, new, 1 if file == V and 'except' in old else -1))
        env = {**os.environ, 'PYTHONPATH': root + ':' + os.environ['PYTHONPATH'], 'VERIFIER_MODULE': '1', 'ARTIFACTS': root,
               'ROS_DOMAIN_ID': str(70 + shard), 'EXAMPLES': '0.15', 'NO_SHRINK': '1'}
        where = subprocess.run([sys.executable, '-c', 'import ros2_pqc_verifier as v, ros2_pqc_crypto as c; print(v.__file__, c.__file__)'],
                               env=env, cwd=HERE, capture_output=True, text=True).stdout.split()
        assert len(where) == 2 and all(p.startswith(root) for p in where), where
        pt = [sys.executable, '-m', 'pytest', '-q', '-x', '-p', 'no:cacheprovider', '--hypothesis-seed=7']
        fz = lambda mode, runs: [sys.executable, 'fuzz_atheris.py', mode, '-seed=7', f'-runs={runs}', '-max_len=3000', f'-artifact_prefix={root}/{mode}-']
        jobs = {'property': [pt + ['test_canonical_props.py', 'test_verifier_props.py']],
                'fuzz': [fz('canonical', 3000), fz('sequence', 4000), fz('cdr', 6000)],
                '節點property': [pt + ['test_live_props.py', '-k', 'sequences']],
                '節點CDR': [[sys.executable, 'live_cdr_fuzz.py', '7', '300']]}
        out = {}
        for tool, cmds in jobs.items():
            hit = []
            for cmd in cmds:
                if 'cdr' in cmd:
                    os.mkdir(f'{root}/corpus')
                    cmd = cmd + [f'{root}/corpus']
                r = subprocess.run(cmd, env=env, cwd=HERE, capture_output=True, text=True, errors='replace')
                if r.returncode:
                    text = r.stdout + r.stderr
                    # 測試基礎設施壞掉不能算偵測到
                    ok = 'AssertionError' in text or 'FAIL case' in text or 'DID NOT RAISE' in text or 'Failing test case' in text or 'Falsifying' in text
                    ok = ok or 'Uncaught Python exception' in text
                    ok = ok and 'AssertionError: verifier 未就緒' not in text
                    # 探針＝連第一筆合法訊息都被拒，屬於最淺的偵測
                    yes = '是(探針)' if 'AssertionError: 探針沒有回應' in text else '是'
                    hit.append(f'錯誤rc={r.returncode}' if not ok else cmd[2] if tool == 'fuzz' else yes)
                    if not ok:
                        print(text[-1500:])
            out[tool] = ','.join(hit) or '否'
        caught = any(v != '否' for v in out.values()) and '錯誤' not in str(out)
        failed += any(v != '否' for v in out.values()) if file is None else not caught
        print(f'{"正常" if file is None and not caught else "抓到" if file and caught else "問題"} | {name} | ' +
              ' | '.join(f'{k}={v}' for k, v in out.items()), flush=True)
    sys.exit(bool(failed))


main()
