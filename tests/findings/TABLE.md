# P1 編號對照表（2026-12-23）

「重複」欄是重複執行中失敗的次數，對照欄則是通過的次數。benchmark 項目 P1-17 至 P1-20、P1-24 為修正對照後重跑 8 次，其餘為 5 次。
失敗訊息取自最終版本的單次執行。測試名稱省略 `test_` 與 `test_control_` 前綴。

| 編號 | 測試 | 目前結果 | 重複 | 失敗訊息 | 對照 |
|---|---|---|---|---|---|
| P1-01 | `p1_01_unauthenticated_node_cannot_command_downstream` | 失敗 | 5/5 | 沒有憑證的節點經由 ['/cmd_vel/raw', '/cmd_vel/verified'] 使下游收到命令 | `p1_01_forged_signed_message_is_rejected` 通過 5/5 |
| P1-02 | `p1_02_commands_accepted_after_signer_restart` | 失敗 | 5/5 | signer 重啟後 10 筆合法命令只有 0 筆被執行，最後 reason：Replayed or stale sequence detected: 10 | `p1_02_both_restarted` 通過 5/5 |
| P1-03 | `p1_03_signer_clock_ahead_does_not_extend_ttl` | 失敗 | 5/5 | signer 時鐘快 60 s、扣留 5 s（TTL 500 ms）仍被接受：OK age_ns=0 | `p1_03_normal_clock` 通過 5/5 |
| P1-03 | `p1_03_verifier_clock_step_back_does_not_revive_expired` | 失敗 | 5/5 | 已判 EXPIRED 的訊息在時鐘倒退 10 s 後被接受：OK age_ns=0 | 同上 |
| P1-04 | `p1_04_remote_use_sim_time_does_not_disable_ttl` | 失敗 | 5/5 | 遠端設定 use_sim_time（successful=True）後，5 s 前的命令變成 OK，age_ns=0 | `p1_04_clock_topic_alone_has_no_effect` 通過 5/5 |
| P1-04 | `p1_04_remote_use_sim_time_does_not_yield_future_signature` | 失敗 | 5/5 | 遠端設定 use_sim_time（successful=True）後，取得時間戳在未來 365 天的合法簽章 | 同上 |
| P1-05 | `p1_05_older_go_not_executed_after_newer_stop` | 失敗 | 5/5 | stop 之後，較舊的 go 仍被執行：OK，順序 [0.0, 1.0] | `p1_05_in_order` 通過 5/5 |
| P1-06 | `p1_06_command_for_robot_a_not_accepted_by_robot_b` | 失敗 | 5/5 | 給 robot_a 的命令被 robot_b 執行：OK | `p1_06_different_topic_name_is_rejected` 通過 5/5 |
| P1-07 | `p1_07_executed_command_not_replayable_after_verifier_restart` | 失敗 | 5/5 | 已執行的命令在 verifier 重啟後再次執行：OK，age_ns=754617619 | `p1_07_replay_without_restart_and_fresh_after_restart` 通過 5/5 |
| P1-08 | `p1_08_old_session_message_does_not_block_new_session` | 失敗 | 5/5 | 舊 session 的一筆 seq=199 使新 session 被拒：['REPLAY', 'REPLAY', 'REPLAY']... | `p1_08_clean_double_restart` 通過 5/5 |
| P1-09 | `p1_09_disabled_key_stops_working_without_restart` | 失敗 | 5/5 | trust store 改為 enabled: false 後 3 s 內的結果：['OK', 'OK', 'OK', 'OK', 'OK', 'OK'] | `p1_09_disabled_key_after_restart` 通過 5/5 |
| P1-09 | `p1_09_trust_store_path_change_is_applied_or_refused` | 失敗 | 5/5 | 更換 trust_store_path 回報成功，但舊 store 仍生效：OK | 同上 |
| P1-10 | `p1_10_non_boolean_enabled_is_not_trusted["false"]` | 失敗 | 5/5 | enabled: "false" 的金鑰仍被信任 | `p1_10_boolean_enabled` 通過 5/5 |
| P1-10 | `p1_10_non_boolean_enabled_is_not_trusted['no']` | 失敗 | 5/5 | enabled: 'no' 的金鑰仍被信任 | 同上 |
| P1-10 | `p1_10_non_boolean_enabled_is_not_trusted[disabled]` | 失敗 | 5/5 | enabled: disabled 的金鑰仍被信任 | 同上 |
| P1-10 | `p1_10_non_boolean_enabled_is_not_trusted[revoked]` | 失敗 | 5/5 | enabled: revoked 的金鑰仍被信任 | 同上 |
| P1-11 | `p1_11_ambiguous_or_unknown_fields_are_not_silently_trusted[duplicate_id]` | 失敗 | 5/5 | duplicate_id：金鑰仍被信任，沒有錯誤 | `p1_11_distinct_ids_load` 通過 5/5 |
| P1-11 | `p1_11_ambiguous_or_unknown_fields_are_not_silently_trusted[not_after]` | 失敗 | 5/5 | not_after：金鑰仍被信任，沒有錯誤 | 同上 |
| P1-11 | `p1_11_ambiguous_or_unknown_fields_are_not_silently_trusted[revoked]` | 失敗 | 5/5 | revoked：金鑰仍被信任，沒有錯誤 | 同上 |
| P1-12 | `p1_12_dockerfile_pins_liboqs_python` | 失敗 | 5/5 | liboqs-python 沒有固定版本：RUN git clone --depth 1 https://github.com/open-quantum-safe/liboqs-python.git &&      cd liboqs-python &&      pip3 install . | `p1_12_full_length_key_and_pinned_liboqs` 通過 5/5 |
| P1-12 | `p1_12_wrong_length_public_key_is_rejected_by_product[0]` | 失敗 | 5/5 | 產品把 0 bytes 的公鑰（應為 1312）直接交給 liboqs-python | 同上 |
| P1-12 | `p1_12_wrong_length_public_key_is_rejected_by_product[1311]` | 失敗 | 5/5 | 產品把 1311 bytes 的公鑰（應為 1312）直接交給 liboqs-python | 同上 |
| P1-12 | `p1_12_wrong_length_public_key_is_rejected_by_product[32]` | 失敗 | 5/5 | 產品把 32 bytes 的公鑰（應為 1312）直接交給 liboqs-python | 同上 |
| P1-13 | `p1_13_private_key_is_never_readable_by_others` | 失敗 | 5/5 | 私鑰已有內容時的權限：[('0o644', 2560)] | `p1_13_final_mode` 通過 5/5 |
| P1-14 | `p1_14_gitignore_covers_private_key_paths` | 失敗 | 5/5 | 未被忽略的私鑰路徑：['src/keys/signer/backup/x.key', 'demo_keys/signer/mldsa44_private.key', 'src/keys/signer/mldsa44_private.key.bak'] | `p1_14_default_path_is_ignored` 通過 5/5 |
| P1-15 | `p1_15_legitimate_commands_survive_flood` | 失敗 | 5/5 | 灌送錯誤 digest（sent=89000 14429/s）時，10 Hz 合法命令只送達 3/20 | `p1_15_no_flood` 通過 5/5 |
| P1-16 | `p1_16_command_older_than_ttl_before_signing_is_not_executed` | 失敗 | 5/5 | 操作端 1.5 s 前發出的命令（TTL 500 ms）仍被執行，回報 age_ns=[1401720] | `p1_16_short_stall` 通過 5/5 |
| P1-17 | `p1_17_benchmark_waits_for_match_before_publishing` | 失敗 | 8/8 | signer 配對前就發佈，遺失 30/80 筆：[0, 1, 2]..[29] | `p1_17_nodes_first` 通過 8/8 |
| P1-18 | `p1_18_e2e_includes_time_before_signing` | 失敗 | 8/8 | signer 停頓 400 ms，但 e2e_ns 最大只有 7.6 ms；100/100 筆 e2e_ns 等於 age_ns | `p1_18_no_stall` 通過 8/8 |
| P1-19 | `p1_19_benchmark_terminates_despite_loss` | 失敗 | 8/8 | 最後一筆命令後 10 s 仍未結束；CSV 52/80 筆 | `p1_19_terminates_without_loss` 通過 8/8 |
| P1-20 | `p1_20_csv_sequence_identifies_the_command` | 失敗 | 8/8 | CSV 記錄 1..50，實際通過的命令是 30..79 | `p1_20_without_loss` 通過 8/8 |
| P1-21 | `p1_21_lost_commands_reduce_success_rate` | 失敗 | 5/5 | 送出 100 筆、記錄 99 筆，成功率寫成 100.0% | `p1_21_failed_and_complete` 通過 5/5 |
| P1-22 | `p1_22_non_finite_command_is_not_forwarded[-inf]` | 失敗 | 5/5 | linear.x=-inf 以已驗證命令轉送 | `p1_22_extreme_finite_value` 通過 5/5 |
| P1-22 | `p1_22_non_finite_command_is_not_forwarded[inf]` | 失敗 | 5/5 | linear.x=inf 以已驗證命令轉送 | 同上 |
| P1-22 | `p1_22_non_finite_command_is_not_forwarded[nan]` | 失敗 | 5/5 | linear.x=nan 以已驗證命令轉送 | 同上 |
| P1-24 | `p1_24_sign_ns_is_measured` | 失敗 | 8/8 | 100/100 筆 sign_ns 為 0 | `p1_24_verify_ns_is_measured` 通過 8/8 |
| P1-25 | `p1_25_verifier_caps_ttl` | 失敗 | 5/5 | 一天前簽的命令仍被執行：OK，ttl_ms=4294967295 | `p1_25_default_ttl_expires` 通過 5/5 |
| P1-26 | `p1_26_ttl_checked_at_publish_time` | 失敗 | 5/5 | 驗章途中停頓 2 s（TTL 500 ms）後仍發佈：OK age_ns=917367 | `p1_26_short_stall` 通過 5/5 |
| P1-27 | `p1_27_ttl_change_is_applied_or_refused` | 失敗 | 5/5 | 設定 ttl_ms=50 回報成功，但簽出的訊息仍為 500 | `p1_27_ttl_at_startup` 通過 5/5 |
| P1-28 | `p1_28_command_executed_once_with_two_verifiers` | 失敗 | 5/5 | 送出 10 筆命令，/cmd_vel/verified 收到 20 筆 | `p1_28_single_verifier` 通過 5/5 |
| P1-30 | `p1_30_signer_recovers_or_exits_when_key_missing_at_start` | 失敗 | 5/5 | 私鑰恢復 5 s 後，signer 仍存活但不簽章 | `p1_30_files_present_at_start` 通過 5/5 |
| P1-30 | `p1_30_verifier_recovers_or_exits_when_store_missing_at_start` | 失敗 | 5/5 | trust store 恢復 5 s 後，verifier 仍存活但回應 INTERNAL_ERROR | 同上 |
| P1-31 | `p1_31_downstream_is_stopped_or_resumed_after_signer_crash` | 失敗 | 5/5 | signer 死亡後 6 s 沒有重生，也沒有停止命令；最後一筆 linear.x=0.2 angular.z=0.126 | `p1_31_signer_alive` 通過 5/5 |
| P1-32 | `p1_32_non_normalised_stamp_is_rejected` | 失敗 | 5/5 | nanosec=1721560534 超出 [0, 1e9) 仍為 OK | `p1_32_changed_instant_is_rejected` 通過 5/5 |
| P1-33 | `p1_33_header_is_protected_or_documented` | 失敗 | 5/5 | 竄改 header 後為 OK，且規格與威脅模型都沒有說明 header 不受保護 | `p1_33_signed_field_is_protected` 通過 5/5 |
| P1-34 | `p1_34_negative_stamp_is_reported_as_input_error` | 失敗 | 5/5 | 畸形輸入被回報為內部錯誤：Internal verification error: argument out of range | `p1_34_bad_version_is_reported_as_schema_error` 通過 5/5 |
| P1-35 | `p1_35_event_strings_are_bounded_and_printable[4MiB-payload_schema]` | 失敗 | 5/5 | 未受信任的 payload_schema 使事件含 4194360 字元、0 個控制字元 | `p1_35_normal_event` 通過 5/5 |
| P1-35 | `p1_35_event_strings_are_bounded_and_printable[4MiB-source_id]` | 失敗 | 5/5 | 未受信任的 source_id 使事件含 8388683 字元、0 個控制字元 | 同上 |
| P1-35 | `p1_35_event_strings_are_bounded_and_printable[ansi-payload_schema]` | 失敗 | 5/5 | 未受信任的 payload_schema 使事件含 75 字元、2 個控制字元 | 同上 |
| P1-35 | `p1_35_event_strings_are_bounded_and_printable[ansi-source_id]` | 失敗 | 5/5 | 未受信任的 source_id 使事件含 113 字元、4 個控制字元 | 同上 |
| P1-36 | `p1_36_signer_warns_or_refuses_loose_private_key` | 失敗 | 5/5 | 0777 的私鑰照常載入，日誌為 'liboqs-python faulthandler is disabled\n' | `p1_36_errors_are_visible_in_log` 通過 5/5 |
| P1-36 | `p1_36_verifier_warns_or_refuses_loose_trust_store` | 失敗 | 5/5 | 0777 的 trust store 照常載入，日誌為 'liboqs-python faulthandler is disabled\n' | 同上 |
| P1-37 | `p1_37_overwrite_keeps_unrelated_trust_entries` | 失敗 | 5/5 | 更新 demo_source 的金鑰後，robot_b 的信任項目消失；剩下 [('demo_source', 'demo_mldsa44_key_1')] | `p1_37_regenerated_entry_is_usable` 通過 5/5 |
| P1-37 | `p1_37_public_key_is_replaced_atomically` | 失敗 | 5/5 | 覆寫期間，執行中的 verifier 可讀到的公鑰大小：{1312, 0} | 同上 |
| P1-38 | `p1_38_cost_does_not_scale_with_window_size` | 失敗 | 5/5 | 視窗 64→4096（64 倍），每筆 3.3→125.8 µs（39 倍） | `p1_38_same_size_is_stable` 通過 5/5 |
| P1-39 | `p1_39_existing_tests_detect_encoding_mutations` | 失敗 | 5/5 | 14/16 種突變未被既有測試發現：["移除 struct.pack('<B', self.payload_version)", '移除 _pack_string(self.payload_schema)', '移除 _pack_string(topic_name)', '移除 _pack_stri… | `p1_39_mutated_package_is_the_one_imported` 通過 5/5 |
| P1-40 | `p1_40_sigterm_is_a_clean_exit[signer]` | 失敗 | 5/5 | signer 收到 SIGTERM 後離開碼為 1：['rclpy.executors.ExternalShutdownException'] | `p1_40_sigint_is_a_clean_exit` 通過 5/5 |
| P1-40 | `p1_40_sigterm_is_a_clean_exit[verifier]` | 失敗 | 5/5 | verifier 收到 SIGTERM 後離開碼為 1：['rclpy.executors.ExternalShutdownException'] | 同上 |
| P1-23 | 未寫 | — | — | 沒有延遲要求可作為期望 | — |
| P1-29 | 未寫 | — | — | 根因 NOT PROVEN，且不在產品程式碼 | — |
