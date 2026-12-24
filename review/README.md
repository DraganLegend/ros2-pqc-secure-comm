# 安全審查與修復總覽

- 日期：2026-12-24。原始版本 `b15ff2d`（`main`），修正版的產品程式碼是 `1ded93d`，分支 `claude/security-hardening-v1`。
- 本分支彙整程式碼、測試、部署文件與各階段報告。沒有合併到 `main`，也沒有開 PR。
- 用語：**PROVEN** 有實際輸出；**NOT PROVEN** 證據不足；**未執行** 沒有做。嚴重度是審查者的判斷。

## 1. 現況

| 項目 | 狀態 |
|---|---|
| 中度以上的發現 | 19 項已修復；P1-06 部分修復；P1-01、P1-15 要啟用 SROS2 才擋得住；P1-28 只有警告 |
| 低度與資訊項 | 14 項已修復，其中 P1-32、P1-34、P1-40 各有剩餘部分；P1-23、P1-24、P1-29 不改產品程式碼。逐項見第 2 節 |
| 訊息格式 | `.msg`、canonical 編碼與 `payload_version` 都沒有改 |
| 反駁 | `c965a7e`（中度以上的修正）已由另外兩個討論串反駁並複驗。低度項的修正（`17e626d`、`1ded93d`）也由兩個討論串反駁，都未能推翻：[時鐘、重放視窗、signer 重啟](fix-rebuttal/HARDENING.md)，[金鑰工具、時間戳、缺檔重試、事件字串與測試](v1-hardening-rebuttal/REBUTTAL.md) |
| 延遲 A/B | 已對 `1ded93d` 量測：穩定期 p50、p99 的差異 NOT PROVEN；冷啟動遺失變多 PROVEN。**這份 A/B 尚未經過反駁**，見第 6 節 |
| 環境 | 雲端 x86_64、單機、Fast DDS。arm64、跨主機、實機、其他 DDS：未執行 |

這不表示系統安全。測試只涵蓋列出的情境。

## 2. 每項發現的最終狀態

位置是修正後的行號。`V`＝`src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py`，`S`＝`src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py`，
`C/`＝`src/ros2_pqc_crypto/ros2_pqc_crypto/`，`B`＝`src/ros2_pqc_bench/ros2_pqc_bench/latency_runner.py`。
重現方式：`tests/findings/run.sh -k p1_<編號>`；要重現原問題，在前面加上 `PRODUCT=<b15ff2d 的 checkout>`。

### 高度、中度與設計邊界

| 編號 | 發現 | 狀態 | 修正位置 |
|---|---|---|---|
| P1-01 | 任何節點都能送 raw 或直接發佈 verified | **只有啟用 SROS2 才擋得住** | `src/ros2_pqc_bringup/security/policy.xml`、[設定步驟](../docs/sros2_zh.md) |
| P1-02 | 只重啟 signer 就長時間拒收 | 已修復 | `S:150` |
| P1-03 | 未來時間戳與時鐘倒退使 TTL 失效 | 已修復，**但開機時鐘會落後的平台在預設設定下仍可被利用**，見第 3 節 | `V:225-245`、`V:247-275` |
| P1-04 | 可遠端切換 `use_sim_time` | 已修復 | `V:153`、`S:93` |
| P1-05 | 舊命令可在新命令之後執行 | 已修復 | `V:63`、`verifier.yaml` |
| P1-06 | 另一台機器人接受同一命令 | 部分修復：不同 namespace 已分開；同在根 namespace 又共用金鑰仍會互相接受 | `V:75`、`C/adapters/base.py` |
| P1-07 | verifier 重啟後可重放 | 已修復 | `V:127-130` |
| P1-08 | 舊 session 阻擋新 session | 已修復 | `S:150` |
| P1-09 | 停用金鑰須重啟 | 已修復，約 1 秒生效 | `C/key_store.py:87`、`V:211` |
| P1-10、P1-11 | trust store 設定寫錯卻照樣信任 | 已修復 | `C/key_store.py:17`、`:101` |
| P1-12 | 不檢查公鑰長度，相依版本未固定 | 已修復 | `C/oqs_backend.py:35`、`Dockerfile:37` |
| P1-13 | 私鑰曾短暫可被他人讀取 | 已修復 | `C/generate_demo_keys.py:14` |
| P1-14 | `.gitignore` 漏掉私鑰 | 已修復 | `.gitignore` |
| P1-15 | 灌送擠掉合法命令 | **只有啟用 SROS2 才擋得住** | 同 P1-01 |
| P1-16 | 簽章前的延遲不計入 TTL | 已修復，只防延遲，不防偽造 | `S:137`、`S:184` |
| P1-17 至 P1-21 | benchmark 量錯對象、不結束、漏計遺失 | 已修復 | `B`、`scripts/run_and_plot_benchmark.py` |
| P1-22 | NaN、Inf 會轉發 | 已修復 | `V:294`、`S:128` |
| P1-28 | 兩個 verifier 使命令執行兩次 | **只有日誌錯誤**，見第 3 節 | `V:205` |

### 低度與資訊項

| 編號 | 發現 | 狀態 | 做法與位置 |
|---|---|---|---|
| P1-23 | CPU 競爭造成尾端延遲 | 不改程式 | 屬主機排程設定 |
| P1-24 | benchmark 的 `sign_ns` 為 0 | 未修 | 不是安全問題。設定 `ROS2_PQC_TIMING_DIR` 時有實測值；預設要有值，須改 `.msg` 或固定開啟計時 |
| P1-25 | verifier 沒有 TTL 上限 | 已修復 | 新參數 `max_ttl_ms`，預設 1000（`V:82`、`V:255`） |
| P1-26 | 處理中的停頓不計入 age | 已修復 | 驗章後重新讀時間（`V:247`） |
| P1-27 | 執行中改 `ttl_ms` 無效 | 已修復 | 拒絕變更（同 P1-04） |
| P1-29 | verifier 被強制終止後恢復較慢 | 未修 | 不在產品程式碼，根因 NOT PROVEN |
| P1-30 | 啟動時缺檔，之後不恢復 | 已修復 | 每秒重試，期間不簽章、不信任任何金鑰（`V:104`、`S:98`） |
| P1-31 | signer 死亡後不重生 | 已修復 | `app_sig.launch.py:34` 約 1 秒後重啟。不會代發停止命令，馬達端仍需逾時停止 |
| P1-32 | 同一簽章有多種 wire 表示 | 大部分修復 | 拒絕未正規化的時間（`V:51`）。字串後附加 NUL 會被 ROS 2 截掉，節點看不到，仍會通過 |
| P1-33 | `header` 不受簽章保護 | 已寫入文件 | `docs/threat_model_zh.md` |
| P1-34 | 畸形輸入回報不清楚 | 大部分修復 | 負時間戳回報 `SCHEMA_ERROR`（`V:51`）。無法解碼的封包在 ROS 2 層就被丟棄，沒有事件 |
| P1-35 | 超長字串與控制字元進入事件 | 已修復 | 截短並替換（`V:43`）。殘留（低）：`V:264` 的錯誤日誌直接寫入 `source_id` 與 `key_id`，但只有驗章成功後才會執行，未授權者無法利用 |
| P1-36 | 不檢查檔案權限 | 已修復 | 警告，不拒絕（`C/key_store.py:40`、`:81`、`S:115`） |
| P1-37 | 金鑰工具覆寫整份 store | 已修復 | 保留其他項目、原子替換（`C/generate_demo_keys.py:14`、`:27`）。公鑰仍可放在 store 目錄外，這是既有功能 |
| P1-38 | 重放視窗成本隨大小增加 | 已修復 | 每筆固定成本（`C/replay_window.py:22`） |
| P1-39 | 測試抓不到編碼錯誤 | 已修復 | 固定測試向量，16 種突變都抓到（`src/ros2_pqc_crypto/test/test_crypto_core.py`） |
| P1-40 | 其他資訊項 | 部分修復 | SIGTERM 離開碼已改為 0。簽章用途標記見第 3 節。序號改以時間為起點，約 2554 年才會超過上限 |
| N-01 | 閒置節點偶爾不理會 SIGTERM | 已避開 | rclpy 的競爭仍在；兩個節點每秒醒來一次，最多晚約 1 秒結束（`S:87`）。示範與 benchmark 節點沒有處理 |
| Y3 | 日誌只說 signer 時鐘超前 | 已修復 | 改為同時提示本機時鐘可能落後（`V:264`）。停擺本身維持，見 [FIX-REPORT](fix-plan/FIX-REPORT.md) 第 7 節 |

## 3. 需要 Mike 決定的事

| 問題 | 目前做法 | 取捨 |
|---|---|---|
| 部署時是否啟用 SROS2（P1-01、P1-15） | 提供設定，預設不啟用 | 不啟用時，同網路的任何節點都能控制機器人。啟用後要管理憑證，延遲影響未執行 |
| `clock_state_path` 是否預設開啟（P1-03） | 關閉 | 開啟可擋下「停機期間時鐘倒退」的重放，但每秒同步寫一次磁碟，仍有約 1 秒缺口。機器人沒有備援時鐘電池時建議開啟 |
| 第二個 verifier 是否拒絕執行（P1-28） | 只在日誌報錯 | 拒絕可避免重複執行，但沒有 SROS2 時，任何人多開一個發佈者就能讓 verifier 停擺 |
| 簽章是否加上用途標記（P1-40） | 不加，文件要求金鑰不可用於其他協定 | 加上會改變簽章內容，signer 與 verifier 必須同時升級 |

## 4. 這版新增的行為

- `ttl_ms` 超過 1000 的部署，命令會在 1 秒後過期；需要更長時請一起調高 verifier 的 `max_ttl_ms`。
- trust store 不存在時，事件由 `INTERNAL_ERROR` 改為 `KEY_NOT_TRUSTED`。
- `app_sig.launch.py` 的 signer 結束後會自動重啟，因此不可用結束 signer 當作停車手段。要停用請移除 `respawn`。
- 以同一資料夾產生新金鑰時，指向舊公鑰檔的信任項目會移除，不能用來保留舊金鑰。
- 中度以上修正帶來的行為改變與時鐘異常的復原方式，見 [FIX-REPORT](fix-plan/FIX-REPORT.md) 第 4、7 節與[威脅模型](../docs/threat_model_zh.md)。

## 5. 測試結果

都在乾淨的 commit 上執行。`1ded93d` 之後只有測試與文件的改動，`src/` 相同。原始輸出在 [v1-output-2026-12-24/](v1-output-2026-12-24/)。

| 命令 | 結果 | commit |
|---|---|---|
| `review/env/run_checks.sh` | 單元測試 54 項通過；模擬 benchmark 100/100，沒有遺失 | `1ded93d` |
| `tests/findings/run.sh --jobs 3` | 58 個發現測試中 54 個不再重現。仍重現 4 個，都在預期內：P1-01、P1-15、P1-24、P1-28。對照 38 項通過 | `1ded93d` |
| `tests/fixes/run.sh` | 規則 26 項、SROS2 8 項通過。節點測試 5 項通過、1 項失敗，修正測試後 6 項都通過，連續 4 次 | `1ded93d`、`52f117d` |
| `review/phase2-fuzz/run.sh tests` | 通過。保留 5 個已知失敗（規格未定義或 ROS 2 本身的行為） | `6d4b65d` |
| `review/phase2-fuzz/run.sh mutation` | 43 個故意改壞的版本抓到 41 個；補上 2 個測試後，漏掉的 2 個也抓到 | `1ded93d`、`6d4b65d` |

- 失敗的節點測試檢查「停止 launch 後 signer 不會重生」。它以 topic 上的發佈者數量判斷，但被中斷的節點可能沒有向 DDS 登出，數量不會立刻更新。改為直接檢查行程。這個原因是推測；行程沒有殘留或重生已由 4 次測試與 8 次手動啟停確認。
- 突變檢查補測試後，作者只重跑漏掉的 2 個與控制組。反駁者在 `32c891f` 完整重跑，43 個都抓到；其他測試的結果也相同。

執行方式：先跑一次 `review/env/setup.sh`，再執行表中的命令。灌送測試執行時，同一台機器不要跑其他工作。

## 6. 延遲

修正前 `8a226d5` 與這一版 `1ded93d` 當場交替量測，6 輪，雲端 x86_64、單機、100 Hz。**這份 A/B 尚未經過反駁。**

| 指標 | 修正後減修正前 | 95% 區間 | 裁決 |
|---|---|---|---|
| 穩定期 p50 | −0.003 ms | −0.138 到 +0.133 | NOT PROVEN |
| 穩定期 p99 | +0.076 ms | −0.018 到 +0.169 | NOT PROVEN |
| 冷啟動每次平均遺失 | 6.5 → 14.6 筆，多 8.1 筆 | +7.3 到 +8.8 筆 | **PROVEN 變大** |

- NOT PROVEN 不代表沒有變慢：p99 有 5/6 輪變大。
- 次要線索：驗證段 p50 多約 0.015 ms，6 輪同向。原因沒有隔離。
- 冷啟動多遺失，與 verifier 就緒前刻意等 100 ms（P1-07）方向相符。這個原因只在 `c965a7e` 上證明過，這一版沒有重做隔離實驗。機器人啟動後應等 verifier 就緒再送命令。
- 穩定期沒有遺失，也沒有非 OK 的結果。
- 未執行：預設的 20 Hz、SROS2 開啟、跨主機、arm64。
- 長尾的主因是送出端沒有等 DDS 配對就開始送：在第 3 階段的環境 PROVEN；README 舊數據（162.7 ms）是否同因：NOT PROVEN。

先前 `c965a7e` 的 A/B（已反駁，未能推翻）結論相同：穩定期 NOT PROVEN，冷啟動多遺失 6.7 筆 PROVEN。兩次在不同時段量，**數字不可相減**，不能據此判斷哪一版較快。

報告：[這一版的 A/B](phase3-latency/AB-REPORT-1ded93d.md)、[長尾分析](phase3-latency/REPORT.md)、[修正前基準](phase3-latency/BASELINE.md)、[`c965a7e` 的 A/B](phase3-latency/AB-REPORT.md)與[反駁](phase3-ab-rebuttal/REPORT.md)。
重跑：`AFTER=1ded93d bash review/phase3-latency/run_ab.sh`。

## 7. 報告與原始數據

下列報告原樣複製，沒有改寫；內容反映當時的版本。報告引用的數據檔與重現腳本留在來源分支，所以部分相對連結在這裡打不開。

| 主題 | 報告 | 來源分支與 commit |
|---|---|---|
| 第 1 階段彙整 | [PHASE1-REPORT](PHASE1-REPORT.md) | `claude/project-thread-hq6jfd` @ `a22f08f` |
| 重放 | [審查](replay/REPORT.md)、[反駁](replay-rebuttal/REPORT.md) | `…-3zbpfh` @ `ba3e8ed`、`…-kiei3q` @ `a8783d1` |
| TTL 與時鐘 | [審查](ttl-clock/REPORT.md)、[反駁](ttl-rebuttal/REBUTTAL.md) | `…-rdzm67` @ `0d6e344`、`…-3zbpfh` @ `ba3e8ed` |
| 節點重啟 | [審查](restart/REPORT.md)、[反駁](rebuttal-restart/REPORT.md) | `…-kiei3q` @ `a8783d1`、`…-rdzm67` @ `0d6e344` |
| trust store | [審查](trust-store/REPORT.md)、[反駁](trust-store-rebuttal/REPORT.md) | `…-ohsdyt` @ `c78ccd4`、`…-3bdtlh` @ `60ed2c0` |
| canonical binary | [審查](canonical/REPORT.md)、[反駁](canonical-rebuttal/REBUTTAL.md) | `…-h9snv0` @ `3e3c06c`、`…-ohsdyt` @ `c78ccd4` |
| 延遲審查 | [審查](latency/REPORT.md)、[反駁](latency-rebuttal/REPORT.md) | `…-3bdtlh` @ `60ed2c0`、`…-h9snv0` @ `3e3c06c` |
| 測試的查核 | [發現測試](phase2-audit/REPORT.md)、[fuzz](fuzz-audit/AUDIT.md)、[N-01](n01-rebuttal/REBUTTAL.md) | `…-xh905u` @ `4d65972`、`…-jkdtch` @ `7bd73af` |
| 修復 | [計畫](fix-plan/PLAN.md)、[報告](fix-plan/FIX-REPORT.md) | `…-rnoc36` @ `9eae1b2` |
| 修復的反駁 | [時鐘與順序](fix-rebuttal/REPORT.md)、[複驗](fix-rebuttal/RECHECK.md)、[低度項](fix-rebuttal/HARDENING.md)、[測試與信任設定](phase2-fix-rebuttal/REBUTTAL.md)、[低度項的測試與信任設定](v1-hardening-rebuttal/REBUTTAL.md) | `…-rdzm67` @ `0d6e344`（低度項 `b3e2e6d`）、`…-xh905u` @ `4d65972`（低度項 `575351a`） |
| 延遲量測 | [反駁](phase3-rebuttal/REPORT.md)，其餘見第 6 節 | `…-2rs6f2` @ `859095e`、`…-h9snv0` @ `3e3c06c` |

`…` 代表 `claude/project-thread`。全部分支都保留。
