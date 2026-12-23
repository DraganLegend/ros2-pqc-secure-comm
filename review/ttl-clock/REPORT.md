# TTL 與時鐘處理審查

- 日期 2026-12-23；產品程式碼基準 `b15ff2d`（`main`），未修改 `src/`。
- 環境：`review/env/`（amd64、Humble、liboqs 0.14.0、rmw_fastrtps_cpp），另加 jammy 套件 libfaketime 0.9.8。
- 完整輸出：[results-2026-12-23.txt](results-2026-12-23.txt)。

## 結論

TTL 的單位換算、邊界、以及 `source_stamp` 與 `ttl_ms` 的簽章保護都正確。問題在於 **TTL 完全相信兩端時鐘**：
未來時間戳一律當成 age 0，verifier 的時鐘可倒退，也可被遠端參數改掉。三者都會讓 500 ms 的 TTL 失去作用。
另外，TTL 內扣留的舊指令可以在較新的 STOP 之後生效。

| 編號 | 發現 | 嚴重度 | 狀態 |
|---|---|---|---|
| TTL-01 | 未來時間戳無上限地被接受，且回報 age 0 | 中 | PROVEN |
| TTL-02 | 可在執行期遠端把節點切到 `use_sim_time`，使 TTL 失效 | 中（見前提） | PROVEN |
| TTL-03 | TTL 內可延遲並重排：STOP 之後舊的 GO 仍被轉送 | 中 | PROVEN |
| TTL-04 | verifier 用可跳動的系統時鐘：倒退會讓已過期訊息復活，前跳會拒絕合法訊息 | 中 | PROVEN（以 libfaketime 模擬） |
| TTL-05 | TTL 由 signer 決定，verifier 沒有上限（最大約 49.7 天） | 低 | PROVEN |
| TTL-06 | TTL 從簽章時起算，raw 端的延遲不計入 | 低 | PROVEN |
| TTL-07 | age 只在 callback 開頭取樣，之後的停頓不計入 | 低 | PROVEN（注入停頓）；自然發生 NOT PROVEN |
| TTL-08 | 執行期改 `ttl_ms` 回報成功但不生效 | 低 | PROVEN |

嚴重度是審查者的判斷，不是 CVSS。

### 判讀嚴重度的共同前提

repo 預設設定沒有 DDS 存取控制。能加入同一 DDS domain 的攻擊者，可以直接發佈 `/cmd_vel/raw` 讓 signer 代簽
（本測試的攻擊端沒有私鑰，也是這樣取得簽章的），或依程式碼直接發佈 `/cmd_vel/verified`（後者未執行）。
在這種部署下，本報告的攻擊**不增加**攻擊者的能力。以下嚴重度假設 raw 與 verified 端已另外隔離，
只有簽章後的路段暴露；這是應用層簽章有意義的部署方式。本審查沒有測試任何 SROS2 或隔離設定（未執行）。

## 重現

```bash
review/env/setup.sh                       # 只需一次
review/ttl-clock/run.sh                   # 全部，實測約 35 秒
review/ttl-clock/run.sh skew reorder      # 只跑指定情境
```

- `boundary_checks.py`（B 編號）：同一行程內呼叫產品的 signer 與 verifier callback，只替換時鐘與 publisher。
- `e2e.py`：啟動真正的節點行程。除 `simparam` 外，signer 的輸出 remap 到 `/tx`，由測試程式決定何時轉送，
  以模擬能扣留封包的 on-path 攻擊者。實際在網路上扣留 DDS 封包：未執行。
- 輸出中的 `harness_now-stamp` 是送達後約 0.2 秒才取值；`reported_age` 是 verifier 自己回報的值。
- 對照組 `control`：即時送達為 OK，扣留 3 秒為 EXPIRED，所以下列結果不是 TTL 檢查本來就沒執行。

## 發現

### TTL-01 未來時間戳無上限地被接受

- 位置：`src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py:90`（`max(0, now_ns - source_stamp_ns)`）、`:138`。
- 前提：signer 時鐘比 verifier 快 D（偏移、NTP 錯誤，或 TTL-02 的手法），且攻擊者能扣留訊息。
- 影響：有效期由 `ttl` 變成 `ttl + D`，沒有上限。`VerificationEvent.age_ns` 顯示 0，監控看不出時鐘異常。
  若 verifier 重啟而失去 replay 狀態，未過期的未來訊息也能重送（依程式碼推論，由重啟狀態討論串驗證）。
- 文件落差：`docs/threat_model_zh.md:44` 寫的是單純相減，沒有提到歸零，也沒有寫明需要時鐘同步。
- 重現：`run.sh skew`；`run.sh boundary` 的 B7。

```text
signer clock +60 s, withheld 5 s (10x ttl): seq=0 ttl_ms=500 -> OK reported_age=0.0ms ... forwarded=1
B7   as-expected stamp 365 days in the future: OK age_ns=0 forwarded=1
```

- 可推翻的證據：`:90` 之前或之後存在對負 age 的拒絕；或在 D 大於容許值時結果不是 OK。

### TTL-02 執行期可遠端切換 `use_sim_time`

- 位置：`verifier_node.py:88` 與 `src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py:83` 都用 `get_clock()`。
  兩個節點都未限制 `use_sim_time`。rclpy 3.3.22 的 `rclpy/time_source.py` `_on_parameter_event` 會在執行期套用，
  `clock_callback` 接受任何人發佈的 `/clock`。
- 前提：攻擊者能呼叫節點的參數服務；不需要私鑰。
- 影響：
  1. **verifier 端**：切換後若沒有 `/clock`，時間為 0，所有訊息 age 都是 0，TTL 等於關閉。
     signer 與 verifier 都重啟過後，攻擊者重送先前錄到、sequence 較高的訊息就會被接受。
     這次測試不需扣留封包。重送還會推高 replay window，使後續合法訊息被判 REPLAY。
  2. **signer 端**：攻擊者用 `/clock` 指定時間，取得未來 365 天的合法簽章，不需更動 verifier。
- 誤設也有同樣結果：只有 verifier 開啟 `use_sim_time` 時 TTL 會無聲失效，日誌與 event 都沒有警告。
- 重現：`run.sh simparam simsigner`。

```text
session A replay before attack: seq=79 ttl_ms=500 -> EXPIRED reported_age=5084.5ms ... forwarded=0
$ ros2 param set /ros2_pqc_verifier use_sim_time true
  Set parameter successful
session A replay after use_sim_time=true: seq=79 ttl_ms=500 -> OK reported_age=0.0ms ... forwarded=1
session B next legitimate message: seq=1 -> REPLAY
```

- 可推翻的證據：在專案建議的部署下參數服務無法被該攻擊者呼叫。例如提供 SROS2 policy 並實測
  `set_parameters` 被拒。目前 repo 沒有這樣的 policy。

### TTL-03 TTL 內可延遲並重排

- 位置：`verifier_node.py:138-147`；`src/ros2_pqc_crypto/ros2_pqc_crypto/replay_window.py:26-31`
  接受 window 內較舊但未見過的 sequence。
- 前提：攻擊者能扣留或延遲訊息。只能發佈與訂閱的攻擊者通常做不到，因為原訊息會先到並占用 sequence。
- 影響：預設 500 ms 內，舊的 GO 可在較新的 STOP 之後被轉送，`/cmd_vel/verified` 的最後一筆變成 GO。
  效果持續到下一筆指令；若 STOP 之後不再送指令，就不會被覆蓋。
- 重現：`run.sh reorder`；`run.sh boundary` 的 B14（扣留 450 ms）。

```text
STOP (newer): seq=1 ttl_ms=500 -> OK reported_age=2.6ms ... forwarded=1
GO (older, withheld): seq=0 ttl_ms=500 -> OK reported_age=216.5ms ... forwarded=1
/cmd_vel/verified linear.x order: [0.0, 1.0]
```

- 可推翻的證據：`/cmd_vel/verified` 不會出現 sequence 較小的指令排在較大者之後。
  若主張這是 sliding window 的預期設計，則屬風險接受；行為本身仍成立。

### TTL-04 verifier 時鐘跳動

- 位置：`verifier_node.py:88`（ROS clock，未啟用 sim time 時即系統時間）、`:138-141`（過期訊息不寫入 replay 狀態）。
- 前提：系統時間發生 step，例如 NTP 校時、手動改時或 VM 還原。倒退情境另需攻擊者握有未曾送達的訊息。
- 影響：
  - 倒退：先前判 EXPIRED 的訊息再送一次即被接受，因為它從未占用 sequence。
  - 前跳：兩端相差超過 TTL 時，合法訊息全部 EXPIRED，直到時鐘重新對齊（fail closed，影響可用性）。
  - 已接受過的訊息在倒退後仍會被 replay window 擋下（依 `:141` 與 B13 推論，未單獨測試）。
- 重現：`run.sh rollback forward`。只改 verifier 行程看到的系統時間，不改主機時鐘。

```text
withheld 3 s: seq=0 ttl_ms=500 -> EXPIRED reported_age=3007.8ms ... forwarded=0
same message after verifier clock steps back 10 s: seq=0 ttl_ms=500 -> OK reported_age=0.0ms ... forwarded=1
fresh message, verifier clock +2 s: seq=1 ttl_ms=500 -> EXPIRED reported_age=2002.6ms ... forwarded=0
```

- 可推翻的證據：真實主機上 step 系統時鐘時，`get_clock().now()` 不跟著變動。真實主機 step：未執行。

### TTL-05 verifier 沒有 TTL 上限

- 位置：`signer_node.py:33,42`；`verifier_node.py:138` 直接採用 `msg.ttl_ms`，verifier 沒有對應參數。
- 前提：signer 誤設，或 signer 端設定遭竄改。沒有私鑰者改不了 TTL（B9）。
- 影響：受信任的 signer 可簽出最長約 49.7 天有效的指令，verifier 部署者無法限制。
- 重現：`run.sh ttlmax`；B5、B6。

```text
ttl_ms=2^32-1, withheld 5 s: seq=0 ttl_ms=4294967295 -> OK reported_age=5011.9ms ... forwarded=1
B5   as-expected ttl=2^32-1, age=49 days: OK age_ns=4233600000000000 forwarded=1
```

- 可推翻的證據：verifier 有任何設定或檢查會拒絕過大的 `ttl_ms`。

### TTL-06 raw 端延遲不計入 TTL

- 位置：`signer_node.py:83-84` 在處理 raw 訊息時才取時間；`Twist` 沒有時間欄位，raw 佇列深度 10（`:60-64`）。
- 前提：signer 停頓、過載，或 raw 路段延遲。
- 影響：數秒前的指令會得到全新時間戳，並在 verifier 顯示為幾毫秒。
  `docs/message_spec_zh.md` 已寫明 `source_stamp` 是簽章時間，所以這是設計限制；
  但威脅模型的「過期命令拒絕」沒有說明不含這一段。
- 重現：`run.sh rawstale`，以 SIGSTOP 暫停 signer 5 秒。

```text
raw command issued 6.8 s earlier: seq=0 ttl_ms=500 -> OK reported_age=3.9ms ... forwarded=1
```

- 可推翻的證據：signer 能辨識並丟棄排隊過久的 raw 訊息。

### TTL-07 age 取樣後的停頓不計入

- 位置：`verifier_node.py:88` 取樣，`:113` 每筆讀公鑰檔、`:135` 驗章，`:147` 才發佈，中間不再檢查時間。
- 前提：verifier 在這段期間停頓超過剩餘 TTL。攻擊者能否遠端造成：NOT PROVEN。
- 影響：轉送時實際 age 已超過 TTL，仍判 OK。正常情況下這段只有毫秒級以下。
- 重現：B16，在 `verify` 內注入 2 秒停頓。

```text
B16  as-expected injected 2 s stall inside verify (wall 2.0 s): OK age_ns=0 forwarded=1
```

- 可推翻的證據：發佈前有第二次 age 檢查。

### TTL-08 執行期修改 `ttl_ms` 無效但回報成功

- 位置：`signer_node.py:42` 只在建構時讀取，沒有參數 callback，也未宣告為 read-only。
- 影響：操作者以為已縮短 TTL，實際仍是舊值；`ros2 param get` 也會顯示新值。
- 重現：`run.sh ttlparam`。

```text
$ ros2 param set /ros2_pqc_signer ttl_ms 50
  Set parameter successful
$ ros2 param get /ros2_pqc_signer ttl_ms
  Integer value is: 50
ttl_ms in next signed message: 500
```

- 可推翻的證據：設定後的下一筆訊息 `ttl_ms` 為 50。

## 已檢查，未發現問題

| 項目 | 結果 | 依據 |
|---|---|---|
| 單位換算 ms 到 ns | 正確，Python 整數不溢位 | B1 至 B6 |
| 邊界 | `age == ttl` 接受，多 1 ns 即拒絕，與文件的 `>` 一致 | B1、B2 |
| `ttl_ms=0` | 只有 age 恰為 0 才接受 | B3、B4 |
| 竄改 `source_stamp` 或 `ttl_ms` | DIGEST_MISMATCH；重算 digest 後為 SIG_INVALID | B8、B9 |
| TTL 內重送已接受的訊息 | REPLAY | B13 |
| 過期訊息是否推進 replay window | 不會，因此過期訊息不能用來擠掉合法 sequence | `verifier_node.py:138-141`，B15 |
| `ttl_ms` 為 -1 或 2^32 | signer 丟棄並記錄錯誤，不會繞回成其他值 | B17 |
| 負數秒 | 拒絕，verifier 不會當掉 | B12 |

## 觀察（不列為弱點）

- `header.stamp` 不在簽章範圍，可被改動（B10）。verifier 不使用它，但下游或記錄工具不應信任。
- 偽造的負數時間戳回報 INTERNAL_ERROR 而非專用代碼（B12），會混淆內部故障與惡意輸入。
- 未正規化的 `nanosec` 只要總和相同就通過驗章（B11）。指令內容與 sequence 不變，未見可利用影響。
- 2038-01-19 後 `source_stamp.sec`（int32）溢位，signer 會丟棄所有訊息（B18）。這是 ROS 2 訊息型別的限制。

## 未執行與未證明

- 跨主機、實機、arm64、其他 RMW：未執行。
- 真實 NTP 攻擊或主機時鐘 step：未執行，以 libfaketime 代替。
- 真實網路上扣留 DDS 封包：未執行，以 topic remap 代替。
- SROS2 能否擋下 TTL-02：NOT PROVEN。
- TTL-02 的 verifier 端情境中，兩個節點由測試程式正常關閉後重啟；攻擊者能否自行促成重啟：NOT PROVEN。
