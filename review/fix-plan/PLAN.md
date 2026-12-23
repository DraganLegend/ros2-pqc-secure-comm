# 修復計畫：PROVEN 發現的取捨、做法與順序

- 日期：2026-12-23。產品基準 `b15ff2d`。本文件是動工前的計畫，內容未改寫；實作與測試結果見 [FIX-REPORT.md](FIX-REPORT.md)。
- 發現內容、證據與嚴重度沿用 `claude/project-thread-hq6jfd` @ `a22f08f` 的 `review/PHASE1-REPORT.md`，本次沒有重新驗證；另對照 `b15ff2d` 原始碼確認修改位置。
- Mike 的範圍（2026-12-23）：中度以上都修，低度先記錄。有條件或有分歧、可能為中的項目，依較高者處理。
- 延遲欄是依程式碼推論的方向，**都是 NOT PROVEN**，由 A/B 量測決定。

## 1. 結論

| 處理 | 數量 | 編號 |
|---|---:|---|
| 修復 | 19 | P1-02 至 P1-05、P1-07 至 P1-14、P1-16 至 P1-22 |
| 部分修復，其餘靠部署 | 4 | P1-01、P1-06、P1-15、P1-28 |
| 只記錄 | 17，另加 N-01 | P1-23 至 P1-27、P1-29 至 P1-40 |

- **`.msg` 與 canonical 編碼規則都不改。** `payload_version` 維持 1。改變的是欄位「填什麼值」與 verifier「接受什麼」，見第 4 節。
- P1-01（繞過簽章）與 P1-15（灌送）無法只靠應用層解決。會提供 SROS2 設定與文件；沒有實測通過前標「未執行」，不算已修復。

## 2. 要修的項目，依建議順序

順序原則：先處理會互相依賴的命令時效與順序，再處理信任設定，最後是 benchmark。每列為一個可獨立審閱的 commit，必要時再拆小。

「格式」欄：否＝`.msg`、編碼規則與欄位值的意義都不變；值＝格式不變，但欄位值或接受條件改變。

### 2.1 命令時效與順序

| 序 | 編號 | 嚴重度 | 攻擊前提 | 修正方式 | 影響檔案 | 格式 | 對延遲的可能影響 |
|---:|---|---|---|---|---|---|---|
| 1 | P1-02、P1-08 | 高、中 | P1-02 不需攻擊者，只重啟 signer 即發生。P1-08 需能重送舊訊息，且兩端都重啟 | signer 的序號改為 `max(上一號 + 1, 目前時間 ns)`。重啟後的新序號高於舊 session，verifier 不需新增狀態 | `signer_node.py` | 值 | 幾乎沒有（一次比較） |
| 2 | P1-05 | 中 | 能延遲或重排 signed；或 verifier 剛重啟 | 只接受更高的序號：`replay_window_size` 預設與出貨設定由 64 改為 1；大於 1 時啟動警告。`ReplayWindow` 不改 | `verifier_node.py`、`verifier.yaml` | 值 | 每筆重建的集合變小，可能略減 |
| 3 | P1-03 | 中；開機時鐘會落後的平台為高 | signer 時鐘偏快或 verifier 時鐘倒退，並能扣留訊息 | 拒絕領先超過 `max_future_skew_ms`（預設 100）的時間戳。以單調時鐘偵測倒退，倒退後拒絕「倒退前時刻」以前簽的命令 | `verifier_node.py` | 值 | 幾乎沒有（多一次讀時鐘） |
| 4 | P1-07 | 中 | 能旁聽並重送 signed；verifier 在 TTL 內重啟 | 拒絕早於 verifier 就緒時刻的命令。啟動時先等 `max_future_skew_ms`，再定出就緒時刻，涵蓋 signer 偏快的情況 | `verifier_node.py` | 值 | 每筆幾乎沒有；啟動多約 100 ms |
| 5 | P1-04 | 中 | 能呼叫參數服務 | 兩個節點啟動後拒絕所有參數變更，含 `use_sim_time`。這些參數本來就只在啟動時讀取 | `signer_node.py`、`verifier_node.py` | 否 | 不在訊息路徑 |
| 6 | P1-16 | 有分歧：低／中，依中處理 | signer 停頓、過載，或 raw 傳輸延遲 | signer 讀取 DDS 的來源時間，raw 已超過 `ttl_ms` 就不簽。取不到來源時間時照簽並警告一次 | `signer_node.py` | 值 | 每筆多一次比較；executor 有改動，需實測 |
| 7 | P1-22 | 低至中，依中處理 | 上游送出 NaN 或 Inf | signer 拒簽，verifier 以 `SCHEMA_ERROR` 拒絕 | `signer_node.py`、`verifier_node.py` | 值 | 每筆六次 `isfinite`，微小 |

### 2.2 信任、金鑰與部署

| 序 | 編號 | 嚴重度 | 攻擊前提 | 修正方式 | 影響檔案 | 格式 | 對延遲的可能影響 |
|---:|---|---|---|---|---|---|---|
| 8 | P1-10、P1-11 | 中 | 不需攻擊者，設定寫錯即可 | `enabled` 必須是布林值；重複 id、YAML 重複鍵、未知欄位都使載入失敗並說明原因 | `key_store.py` | 否 | 只在載入時 |
| 9 | P1-09 | 中 | 操作者停用金鑰，但節點仍在執行 | 每秒檢查一次 store，有變更就重新載入；內容無效時全部不信任。換鑰必須使用新的 `key_id`，寫入文件 | `key_store.py`、`verifier_node.py`、文件 | 否 | 每秒一次檔案檢查，與驗章共用執行緒，**可能影響尾端，需實測** |
| 10 | P1-12 | 條件式，前提齊備時高 | 公鑰檔毀損，且使用不檢查長度的舊 wrapper | 驗章前檢查公鑰為 1312 bytes；Dockerfile 固定 liboqs-python 的 commit | `oqs_backend.py`、`Dockerfile` | 否 | 每筆一次長度比較 |
| 11 | P1-06 | 中 | 兩台機器信任同一把金鑰，且 `topic_name` 相同 | 被簽的 `topic_name` 加上節點 namespace；可用 `command_scope` 參數覆寫。根 namespace 的 bytes 不變 | `signer_node.py`、`verifier_node.py`、文件 | 值，僅非根 namespace | 沒有新增每筆運算 |
| 12 | P1-13 | 中 | 同主機有其他使用者 | 私鑰以 0600 建立暫存檔再改名 | `generate_demo_keys.py` | 否 | 無 |
| 13 | P1-14 | 中 | 私鑰放在其他路徑或備份 | 擴大 `.gitignore`，並涵蓋 SROS2 keystore | `.gitignore` | 否 | 無 |
| 14 | P1-01、P1-15、P1-28 | 設計邊界，影響高；中；低，條件式中 | 能加入同一 DDS domain。P1-28 是操作者同時啟動兩個 verifier | SROS2 policy 限制各 topic 與參數服務；verifier 發現 `/cmd_vel/verified` 有其他發佈者時記錄錯誤；威脅模型寫明兩端邊界 | 新增 `ros2_pqc_bringup/security/`、`verifier_node.py`、文件 | 否 | 預設不啟用 SROS2，無影響。啟用後會增加加密成本，未執行 |

### 2.3 Benchmark

嚴重度都是中，不需要攻擊者，前提都是使用產品的 benchmark。不影響命令路徑，但量到的數字定義會改變，新舊 CSV 不可比較。

| 序 | 編號 | 修正方式 | 影響檔案 | 格式 |
|---:|---|---|---|---|
| 15 | P1-17 | 等整條路徑配對並收到探針回應後才開始計時 | `latency_runner.py` | 否 |
| 16 | P1-20、P1-18 | 以 runner 自己的編號配對，`e2e_ns` 改為實測送出到收到 verified。兩項必須一起改，否則會產生假延遲 | `latency_runner.py`、README | CSV 欄名不變，`e2e_ns` 意義修正 |
| 17 | P1-19 | 最後一筆送出後逾時就結束，並回報遺失數 | `latency_runner.py` | 否 |
| 18 | P1-21 | 成功率以送出筆數為分母，遺失另列；啟動與穩定期分開 | `run_and_plot_benchmark.py`、`docs/benchmark_summary.md` | 否 |

## 3. 只記錄，暫不修

| 編號 | 嚴重度 | 攻擊或發生前提 | 日後的修正方式 | 影響檔案 | 格式 | 延遲 |
|---|---|---|---|---|---|---|
| P1-23 CPU 競爭尾端 | 低 | 主機過載 | 調整排程優先權，屬部署 | 部署設定 | 否 | 可能改善 |
| P1-24 `sign_ns` 為 0 | 低 | 引用 CSV | 計時分支已有可選的實測值 | `latency_runner.py` | 否 | 無 |
| P1-25 沒有 TTL 上限 | 低 | signer 誤設或遭竄改 | verifier 加上限參數 | `verifier_node.py` | 值 | 微小 |
| P1-26 取樣後停頓 | 低 | 處理途中停頓 | 發佈前再檢查一次 | `verifier_node.py` | 否 | 微小 |
| P1-27 改 `ttl_ms` 無效 | 低 | 執行中改參數 | **序 5 會順帶解決**（改為拒絕） | 同序 5 | 否 | 無 |
| P1-29 SIGKILL 後恢復慢 | 低 | 共享記憶體傳輸 | 不在產品程式碼，根因 NOT PROVEN | — | 否 | — |
| P1-30 啟動缺檔不恢復 | 低 | 啟動瞬間檔案不可讀 | 重試或直接結束 | 兩個節點 | 否 | 無 |
| P1-31 signer 死亡無停止命令 | 低 | signer 異常結束 | launch 重生；底盤逾時停止 | launch | 否 | 無 |
| P1-32 多種 wire 表示 | 低 | 能改寫 signed | 拒絕 `nanosec` 超出範圍 | `verifier_node.py` | 值 | 微小 |
| P1-33 `header` 不受保護 | 低 | 日後有元件讀取它 | 文件說明 | 文件 | 否 | 無 |
| P1-34 畸形輸入回報不清楚 | 低 | 負時間戳 | 改回報 `SCHEMA_ERROR` | `verifier_node.py` | 否 | 無 |
| P1-35 事件字串無上限 | 低 | 能發佈 signed | 截斷並清理 | `verifier_node.py` | 值 | 微小 |
| P1-36 不檢查檔案權限 | 低 | 部署權限過寬 | 載入時警告 | `key_store.py` | 否 | 僅載入 |
| P1-37 金鑰工具覆寫 store | 低 | 重複使用工具 | 合併項目並原子替換 | `generate_demo_keys.py` | 否 | 無 |
| P1-38 重放視窗成本 | 低 | 視窗設很大 | 改資料結構；序 2 後預設視窗只有 1 | `replay_window.py` | 否 | 大視窗時改善 |
| P1-39 測試抓不到編碼突變 | 資訊 | 日後改編碼 | 固定測試向量 | 測試 | 否 | 無 |
| P1-40 序號上限、domain separation、離開碼 | 資訊 | 見原報告 | domain separation 需要升版 | 多處 | **domain separation 會改 canonical bytes** | 微小 |
| N-01 閒置時偶爾不回應 SIGTERM | 低 | rclpy 關閉競爭 | 不在產品程式碼；監管程式逾時後強制終止 | — | 否 | 無 |

## 4. 規格沒有定義、由我採用的規則

| 規則 | 理由 | 代價或剩餘缺口 |
|---|---|---|
| 序號以時間為起點，之後嚴格遞增 | 不改格式、不需存檔就能分辨新舊 session | 序號不再連續，不能用缺號計算遺失。signer 時鐘倒退後重啟，仍會被拒到時鐘追上，或 verifier 重啟 |
| 只接受更高的序號 | 速度命令只有最新一筆有意義 | 亂序到達的舊命令會被丟棄 |
| 時間戳不可領先超過 100 ms | 仍容許一般的對時誤差；TTL 預設 500 ms | 時鐘差超過 100 ms 的兩台主機會全部拒收，須對時或調整參數。偏快量在容許值內時，有效期最多仍延長 100 ms |
| 早於就緒時刻、或在時鐘倒退前簽的命令，回報 `EXPIRED` | 不新增 result code | 時鐘倒退 D 秒後，同機命令會停擺約 D 秒，這是刻意選擇停止而非放行 |
| 時鐘倒退發生在 verifier **停機期間** | 行程內狀態看不到 | 預設**沒有涵蓋**。另做一個可選、預設關閉的狀態檔（獨立 commit），並要求開機先完成對時 |
| store 無效時全部不信任 | 設定錯誤時停止，不猜測意圖 | 執行中存入錯誤的 store 會使命令中斷 |

**P1-06 的界線：** namespace 只防止「不同 namespace」之間的重放。兩台都在根 namespace、又共用金鑰時仍會互相接受，須各用自己的金鑰，**且** trust store 分開。

**P1-16 的限制：** Humble 的 rclpy 沒有把來源時間交給 callback（已在審查映像查看 `executors.py:398-403`），須覆寫 executor 的內部方法。來源時間由 DDS 提供、沒有簽章，只能擋延遲，不能擋惡意的 raw 發佈者。兩段各自計時，最長仍可能接近兩倍 TTL。

### 新舊版本混用（依程式碼推論，未執行）

| signer | verifier | 預期 |
|---|---|---|
| 新 | 舊 | 可互通。只有 signer 端的修正有效 |
| 舊 | 新 | 可互通，但只重啟 signer 仍會停擺（P1-02） |
| 新 → 降版為舊 | 任一 | 序號變小而全部被拒，須重啟 verifier |
| 兩端在不同的非根 namespace | 任一端為新 | `DIGEST_MISMATCH`，兩端都要升級並設定相同的 `command_scope` |

## 5. 與計時程式碼的相容性

計時分支 `claude/project-thread-2rs6f2` @ `e8888fd` 已核對：

- **直接合併會失去全部 signer 計時。** `timing.py` 以 `sequence` 當作紀錄位置，上限 65,536；序號改以時間為起點後，全部超出範圍，而且不會報錯。
- 做法：只移植 `e8888fd`，再把紀錄位置改為自己的計數。分析程式以命令編號 `tag` 對應，不受影響。runner 的 `sign_ns` 查找須一併調整。
- 保留計時所包裝的屬性：`_adapter`、`_backend`、`_trust_store`、`_subscription.callback`、`_publisher`、`_verified_publisher`、`_event_publisher`。store 重新載入時更新原物件，不換新物件，否則計時會中斷。
- **量測端須知道：** `node_host.py` 用 `rclpy.spin`，不會經過 P1-16 的自訂 executor。A/B 應執行產品執行檔，否則量不到這項成本。

## 6. 驗收方式

先修測試，再驗收：

| 測試 | 要改的地方 |
|---|---|
| P1-02 與對照 | 等 verifier 確實收到新 signer 的訊息，再計數 |
| P1-18 | 直接比對實測端到端，不靠停頓落點 |
| P1-19、P1-20 | 直接製造中途遺失，不依賴啟動遺失；P1-20 排除測試架自己的探針 |

- 每項修正跑對應的失敗測試，最後跑全部 findings、既有測試、fuzz 與 property 測試。不放寬、不略過。
- fuzz 的參考模型依現行文件撰寫，會接受未來時間戳、NaN 與早於啟動的訊息。規則改嚴後，模型要跟著改嚴，並逐項列出改動。
- **修完後仍預期失敗的 findings 測試：** P1-01、P1-15、P1-28，以及第 3 節只記錄的項目。V7（`age_ns` 無法表示負值）也會保留，因為修正它要改 `.msg` 型別。
- SROS2：審查映像已有 `ros2 security` 指令，Fast DDS 函式庫也含安全外掛字串，所以可以嘗試實測。policy 是否有效：**未執行**。
- arm64、跨主機、實機：**未執行**。

## 7. 本次實際檢查

- 讀取第 1、2 階段報告與測試，對照 `b15ff2d` 的節點、`key_store.py`、`replay_window.py`、`latency_runner.py`。
- 以 `85e9c66` 的 `review/env/setup.sh` 建立審查映像，成功。
- 在映像內的最小 rclpy 節點加上「拒絕所有參數變更」的 callback，設定 `use_sim_time` 回傳失敗，時鐘維持真實時間。這只證明序 5 的機制可行，不是產品測試。
- PyYAML 對同一項目內重複的 `enabled: false`、`enabled: true` 只留後者，沒有錯誤，所以序 8 納入重複鍵檢查。
- 沒有執行 findings、fuzz 或任何延遲量測。
