# 安全審查與修復總覽

- 日期：2026-12-24。原始版本 `b15ff2d`（`main`），修正版的產品程式碼是 `309e8cb`，分支 `claude/security-hardening-v1`。
- 本分支彙整程式碼、測試、部署文件與各階段報告。沒有合併到 `main`，也沒有開 PR。
- 用語：**PROVEN** 有實際輸出；**NOT PROVEN** 證據不足；**未執行** 沒有做。嚴重度是審查者的判斷。

## 1. 現況

| 項目 | 狀態 |
|---|---|
| 中度以上的發現 | 19 項已修復；P1-06 部分修復；P1-01、P1-15 要啟用 SROS2 才擋得住；P1-28 只有警告 |
| 低度與資訊項 | 14 項已修復，其中 P1-32、P1-34、P1-40 各有剩餘部分；P1-23、P1-24、P1-29 不改產品程式碼。逐項見第 2 節 |
| 訊息格式 | `.msg`、canonical 編碼與 `payload_version` 都沒有改 |
| 反駁 | `c965a7e`（中度以上的修正）已由另外兩個討論串反駁並複驗。低度項的修正（`17e626d`、`1ded93d`）也由兩個討論串反駁，都未能推翻：[時鐘、重放視窗、signer 重啟](fix-rebuttal/HARDENING.md)，[金鑰工具、時間戳、缺檔重試、事件字串與測試](v1-hardening-rebuttal/REBUTTAL.md)。`91b753e` 的[時鐘狀態](fix-rebuttal/STATE.md)與[一對多](v2-one-to-many-rebuttal/REBUTTAL.md)也已反駁，沒有必須改的問題。`309e8cb` 依建議改了狀態檔的寫入與檢查，已由同一討論串複驗通過 |
| 延遲 A/B | 已對定版 `309e8cb` 量測並經過反駁，裁決都未能推翻：穩定期 p50、p99 的差異 NOT PROVEN，這**不代表沒有變慢**；冷啟動遺失變多 PROVEN。啟用 SROS2 會變慢，PROVEN。見第 6 節 |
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
| P1-03 | 未來時間戳與時鐘倒退使 TTL 失效 | 已修復。停機期間的時鐘倒退靠預設開啟的時鐘狀態檔察覺，仍有約 1 秒缺口。沒有時鐘電池也不能對時的機器人不適用預設值，見第 3 節 | `V:264-284`、`V:286-314` |
| P1-04 | 可遠端切換 `use_sim_time` | 已修復 | `V:168`、`S:93` |
| P1-05 | 舊命令可在新命令之後執行 | 已修復 | `V:73`、`verifier.yaml` |
| P1-06 | 另一台機器人接受同一命令 | 部分修復：不同 `command_scope` 會拒絕，`robot_id` 使每台有自己的輸出；scope 相同又共用金鑰仍會互相接受，見[一對多說明](../docs/threat_model_zh.md#一對多與群組) | `V:86`、`V:91`、`C/adapters/base.py` |
| P1-07 | verifier 重啟後可重放 | 已修復 | `V:142-145` |
| P1-08 | 舊 session 阻擋新 session | 已修復 | `S:150` |
| P1-09 | 停用金鑰須重啟 | 已修復，約 1 秒生效 | `C/key_store.py:87`、`V:250` |
| P1-10、P1-11 | trust store 設定寫錯卻照樣信任 | 已修復 | `C/key_store.py:17`、`:101` |
| P1-12 | 不檢查公鑰長度，相依版本未固定 | 已修復 | `C/oqs_backend.py:35`、`Dockerfile:37` |
| P1-13 | 私鑰曾短暫可被他人讀取 | 已修復 | `C/generate_demo_keys.py:14` |
| P1-14 | `.gitignore` 漏掉私鑰 | 已修復 | `.gitignore` |
| P1-15 | 灌送擠掉合法命令 | **只有啟用 SROS2 才擋得住** | 同 P1-01 |
| P1-16 | 簽章前的延遲不計入 TTL | 已修復，只防延遲，不防偽造 | `S:137`、`S:184` |
| P1-17 至 P1-21 | benchmark 量錯對象、不結束、漏計遺失 | 已修復 | `B`、`scripts/run_and_plot_benchmark.py` |
| P1-22 | NaN、Inf 會轉發 | 已修復 | `V:333`、`S:128` |
| P1-28 | 兩個 verifier 使命令執行兩次 | **`robot_id` 相同時仍會重複，只有日誌錯誤**，見第 3 節。預期的多台機器人已可分開，不會報錯 | `V:243` |

### 低度與資訊項

| 編號 | 發現 | 狀態 | 做法與位置 |
|---|---|---|---|
| P1-23 | CPU 競爭造成尾端延遲 | 不改程式 | 屬主機排程設定 |
| P1-24 | benchmark 的 `sign_ns` 為 0 | 未修 | 不是安全問題。設定 `ROS2_PQC_TIMING_DIR` 時有實測值；預設要有值，須改 `.msg` 或固定開啟計時 |
| P1-25 | verifier 沒有 TTL 上限 | 已修復 | 新參數 `max_ttl_ms`，預設 1000（`V:97`、`V:294`） |
| P1-26 | 處理中的停頓不計入 age | 已修復 | 驗章後重新讀時間（`V:286`） |
| P1-27 | 執行中改 `ttl_ms` 無效 | 已修復 | 拒絕變更（同 P1-04） |
| P1-29 | verifier 被強制終止後恢復較慢 | 未修 | 不在產品程式碼，根因 NOT PROVEN |
| P1-30 | 啟動時缺檔，之後不恢復 | 已修復 | 每秒重試，期間不簽章、不信任任何金鑰（`V:119`、`S:98`） |
| P1-31 | signer 死亡後不重生 | 已修復 | `app_sig.launch.py:34` 約 1 秒後重啟。不會代發停止命令，馬達端仍需逾時停止 |
| P1-32 | 同一簽章有多種 wire 表示 | 大部分修復 | 拒絕未正規化的時間（`V:54`）。字串後附加 NUL 會被 ROS 2 截掉，節點看不到，仍會通過 |
| P1-33 | `header` 不受簽章保護 | 已寫入文件 | `docs/threat_model_zh.md` |
| P1-34 | 畸形輸入回報不清楚 | 大部分修復 | 負時間戳回報 `SCHEMA_ERROR`（`V:54`）。無法解碼的封包在 ROS 2 層就被丟棄，沒有事件 |
| P1-35 | 超長字串與控制字元進入事件 | 已修復 | 截短並替換（`V:46`）。殘留（低）：`V:303` 的錯誤日誌直接寫入 `source_id` 與 `key_id`，但只有驗章成功後才會執行，未授權者無法利用 |
| P1-36 | 不檢查檔案權限 | 已修復 | 警告，不拒絕（`C/key_store.py:40`、`:81`、`S:115`） |
| P1-37 | 金鑰工具覆寫整份 store | 已修復 | 保留其他項目、原子替換（`C/generate_demo_keys.py:14`、`:27`）。公鑰仍可放在 store 目錄外，這是既有功能 |
| P1-38 | 重放視窗成本隨大小增加 | 已修復 | 每筆固定成本（`C/replay_window.py:22`） |
| P1-39 | 測試抓不到編碼錯誤 | 已修復 | 固定測試向量，16 種突變都抓到（`src/ros2_pqc_crypto/test/test_crypto_core.py`） |
| P1-40 | 其他資訊項 | 部分修復 | SIGTERM 離開碼已改為 0。簽章用途標記見第 3 節。序號改以時間為起點，約 2554 年才會超過上限 |
| N-01 | 閒置節點偶爾不理會 SIGTERM | 已避開 | rclpy 的競爭仍在；兩個節點每秒醒來一次，最多晚約 1 秒結束（`S:87`）。示範與 benchmark 節點沒有處理 |
| Y3 | 日誌只說 signer 時鐘超前 | 已修復 | 改為同時提示本機時鐘可能落後（`V:303`）。停擺本身維持，見 [FIX-REPORT](fix-plan/FIX-REPORT.md) 第 7 節 |

## 3. 設定上的決定

| 問題 | 目前做法 | 狀態與取捨 |
|---|---|---|
| 部署時是否啟用 SROS2（P1-01、P1-15） | 提供設定，預設不啟用 | 兩種都已量測，見第 6 節，是否啟用等 Mike 決定。不啟用時，同網路的任何節點都能竊聽與控制機器人；啟用後穩定期 p50 多 0.450 ms、p99 多 0.600 ms，冷啟動也遺失更多 |
| 是否預設保存時鐘狀態（P1-03） | **預設開啟**，參數 `clock_state_path` 預設 `auto`（`V:77`） | Mike 已決定。每秒寫一次磁碟，在另一個執行緒進行，剛好碰到的命令多約 0.5 ms，見第 6 節。**代價：時鐘若曾短暫超前，校正後只重啟 verifier 不會恢復，還要刪除狀態檔；沒有時鐘電池、也不能網路對時的機器人，每次開機後會拒收命令，直到時鐘追上過去的最大值，可能一直無法動作**。做法見[威脅模型](../docs/threat_model_zh.md#沒有時鐘電池也不能網路對時的機器人) |
| 一對多，以及第二個 verifier（P1-28） | 每台設定自己的 `robot_id`；同一個輸出有兩個發佈者時只報錯 | 依 Mike 提出的一對多情況實作。拒絕執行會讓任何人多開一個發佈者就能使機器人停擺，所以只報錯 |
| 簽章是否加上用途標記（P1-40） | 不加，文件要求金鑰不可用於其他協定 | 等 Mike 決定。加上會改變簽章內容，signer 與 verifier 必須同時升級 |

## 4. 這版新增的行為

- 節點有 namespace 時，verifier 的輸出由 `/cmd_vel/verified` 改為 `/<namespace>/cmd_vel/verified`，`verify_event` 相同。**馬達端與 SROS2 policy 要一起修改**，否則收不到命令。根 namespace 沒有設定 `robot_id` 時不變。
- 多台機器人在同一個 DDS domain 時，每台都要設定 `robot_id`，否則每台都會執行所有 verifier 的命令。修改前已實測：2 台、10 筆命令，共用的輸出收到 20 筆。
- verifier 會在 `~/.ros/ros2_pqc/` 寫入時鐘狀態檔。容器會被重建時，要把這個目錄放在 volume 上。
- `ttl_ms` 超過 1000 的部署，命令會在 1 秒後過期；需要更長時請一起調高 verifier 的 `max_ttl_ms`。
- trust store 不存在時，事件由 `INTERNAL_ERROR` 改為 `KEY_NOT_TRUSTED`。
- `app_sig.launch.py` 的 signer 結束後會自動重啟，因此不可用結束 signer 當作停車手段。要停用請移除 `respawn`。
- 以同一資料夾產生新金鑰時，指向舊公鑰檔的信任項目會移除，不能用來保留舊金鑰。
- 中度以上修正帶來的行為改變與時鐘異常的復原方式，見 [FIX-REPORT](fix-plan/FIX-REPORT.md) 第 4、7 節與[威脅模型](../docs/threat_model_zh.md)。

## 5. 測試結果

在乾淨的 commit 上執行，原始輸出在 [final-output-2026-12-24/](final-output-2026-12-24/)。`309e8cb` 之後只有測試與文件的改動，`src/` 相同。
較早版本的輸出：`91b753e` 在 [multi-robot-output-2026-12-24/](multi-robot-output-2026-12-24/)，`1ded93d` 在 [v1-output-2026-12-24/](v1-output-2026-12-24/)。

| 命令 | 結果 | commit |
|---|---|---|
| `review/env/run_checks.sh` | 單元測試 54 項通過；模擬 benchmark 100/100，沒有遺失 | `309e8cb` |
| `tests/findings/run.sh --jobs 3` | 58 個發現測試中 54 個不再重現。仍重現 4 個，都在預期內：P1-01、P1-15、P1-24、P1-28。對照 38 項通過 | `309e8cb` |
| `tests/fixes/run.sh` | 規則 44 項、節點 7 項、SROS2 9 項都通過 | `309e8cb` |
| `review/phase2-fuzz/run.sh tests` | 通過。保留 5 個已知失敗（規格未定義或 ROS 2 本身的行為） | `1b10422` |
| `review/phase2-fuzz/run.sh mutation` | 45 個故意改壞的版本都抓到：原有 43 個，加上一對多的 2 個。清單不含時鐘狀態檔 | `309e8cb`、`1b10422` |

- 模擬斷電由反駁方在 `309e8cb` 執行（ext4、xfs、btrfs 各 8 次）：檔案最多落後 0.90 秒，`91b753e` 為 1.84 秒。真實硬體斷電未執行。

執行方式：先跑一次 `review/env/setup.sh`，再執行表中的命令。灌送測試執行時，同一台機器不要跑其他工作。

## 6. 延遲

修正前 `8a226d5` 與定版 `309e8cb` 當場交替量測，6 輪，雲端 x86_64、單機、100 Hz。[已反駁](phase3-final-rebuttal/REPORT.md)，三項主要裁決都未能推翻。

| 指標 | 修正後減修正前 | 95% 區間 | 裁決 |
|---|---|---|---|
| 穩定期 p50 | +0.012 ms | −0.029 到 +0.054 | NOT PROVEN |
| 穩定期 p99 | +0.021 ms | −0.152 到 +0.193 | NOT PROVEN |
| 冷啟動每次平均遺失 | 6.8 → 15.6 筆，多 8.8 筆 | +8.3 到 +9.2 筆 | **PROVEN 變大** |

- NOT PROVEN 不代表沒有變慢。事後把計時關與開合併比較，p50 傾向多約 0.04 ms，6/6 輪同向。
- **寫時鐘狀態檔的代價，PROVEN**：每秒最多約一筆命令會變慢。剛好碰到寫檔的命令中位多約 0.5 ms，觀察到的最大約 1.0 ms（這一格只有 11 筆）。約 14.6 萬筆沒有遺失。多數啟動不會遇到，遇到的則每秒都會遇到。
- 驗證段 p50 多 0.024 ms（次要指標），PROVEN。先前在 `1ded93d` 隔離出的原因是新增的檢查，以及驗章後再讀一次時鐘；定版沒有重做隔離。
- 冷啟動多遺失的原因已在 `1ded93d` 隔離，PROVEN：主因是 verifier 就緒前刻意等 100 ms（P1-07），次因是啟動日誌。定版沒有重做。機器人啟動後應等 verifier 就緒再送命令。
- 穩定期沒有遺失，也沒有非 OK 的結果。
- 未執行：預設的 20 Hz、跨主機、arm64、真實 SD 卡或 eMMC、一對多。
- 長尾的主因是送出端沒有等 DDS 配對就開始送：在第 3 階段的環境 PROVEN；README 舊數據（162.7 ms）是否同因：NOT PROVEN。

較早的 `c965a7e` 與 `1ded93d` 也各做過一次 A/B 並經過反駁，裁決相同。各次在不同時段或主機量測，**數字不可相減**，不能據此判斷哪一版較快。

### 啟用 SROS2 的代價

同一份 `91b753e` 開與關交替量測，6 輪，雲端單機、100 Hz。[已反駁](v3-sros2-ab-rebuttal/REBUTTAL.md)，三項裁決都未能推翻。

| 指標 | 啟用減不啟用 | 95% 區間 | 裁決 |
|---|---|---|---|
| 穩定期 p50 | +0.450 ms（2.361 → 2.819） | +0.360 到 +0.539 | **PROVEN 變大** |
| 穩定期 p99 | +0.600 ms（3.764 → 4.315） | +0.473 到 +0.727 | **PROVEN 變大** |
| 冷啟動每次平均遺失 | 14.5 → 21.8 筆，多 7.2 筆 | +6.7 到 +7.7 筆 | **PROVEN 變大** |

- 差值是各輪差的平均，括號內是全部資料合併後的數值，所以不會完全相等。
- 增加的時間在 DDS 的發布與傳輸；簽章與驗證沒有證明改變。穩定期兩版都沒有遺失。
- 啟用後，沒有憑證的節點收不到任何訊息，也插不進命令；不啟用時兩者都做得到。
- `309e8cb` 比 `91b753e` 只多改了時鐘狀態檔，每筆命令的處理相同，反駁者認為差值可以套用；`309e8cb` 啟用 SROS2 的延遲本身未執行。
- 跨主機、arm64、20 Hz、SD 卡：未執行。

### 報告

[定版 `309e8cb` 的 A/B](phase3-ab-final/REPORT.md)、[SROS2 對照](phase3-latency/SROS2-REPORT.md)、[`1ded93d` 的 A/B](phase3-latency/AB-REPORT-1ded93d.md)、[長尾分析](phase3-latency/REPORT.md)、[修正前基準](phase3-latency/BASELINE.md)、[`c965a7e` 的 A/B](phase3-latency/AB-REPORT.md)與[反駁](phase3-ab-rebuttal/REPORT.md)、[`1ded93d` 的 A/B 反駁](phase3-ab2-rebuttal/REPORT.md)。
定版 A/B 與其反駁的 `raw/` 原始檔沒有複製到這裡，分別在 commit `601bed9` 與 `88b082d` 的同一路徑。
重跑：`AFTER=309e8cb bash review/phase3-latency/run_ab.sh`。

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
| 修復的反駁 | [時鐘與順序](fix-rebuttal/REPORT.md)、[複驗](fix-rebuttal/RECHECK.md)、[低度項](fix-rebuttal/HARDENING.md)、[測試與信任設定](phase2-fix-rebuttal/REBUTTAL.md)、[低度項的測試與信任設定](v1-hardening-rebuttal/REBUTTAL.md)、[時鐘狀態](fix-rebuttal/STATE.md)、[一對多](v2-one-to-many-rebuttal/REBUTTAL.md) | `…-rdzm67` @ `0d6e344`（低度項 `b3e2e6d`、時鐘狀態 `0cc9310`）、`…-xh905u` @ `4d65972`（低度項 `575351a`、一對多 `5061483`） |
| 延遲量測 | [反駁](phase3-rebuttal/REPORT.md)，其餘見第 6 節 | `…-2rs6f2` @ `a0950d8`（定版 A/B 的反駁 `88b082d`）、`…-h9snv0` @ `3e3c06c`（定版 A/B `601bed9`、`1ded93d` 的反駁 `77111ce`）、`…-xh905u` @ `246ac06`（SROS2 對照的反駁） |

`…` 代表 `claude/project-thread`。這個版本合併後，部分分支會刪除，上表的 commit 仍可取得：

| 分支 | commit 的去處 |
|---|---|
| `…-3bdtlh`、`…-3zbpfh`、`…-ohsdyt`、`…-kiei3q`、`…-jkdtch` | tag `archive/project-thread-<名稱>`，例如 `archive/project-thread-3bdtlh` |
| `…-rnoc36` | 全部在本分支的歷史中 |
| `…-wj9zgh`（審查環境，[review/env](env/README.md) 的來源） | 檔案與本分支相同；最後的 commit `d9d8b23` 不在本分支的歷史中，但包含在上述每個 archive tag 內 |

其他分支保留。
