# 威脅模型

## 保護目標

v1 聚焦在 ROS 2 command topic 的應用層保護，尤其是 `/cmd_vel/raw` 到 `/cmd_vel/verified` 之間的命令語意。

保護目標：

- 命令完整性
- 命令來源真實性
- replay 防護
- 過期命令拒絕
- 驗證結果可觀測性

## 攻擊者能力

v1 假設攻擊者可能：

- 發佈偽造的 `SignedTwist`
- 修改 command payload
- 重送舊的 signed command
- 發送過期 command
- 使用未受信任 key id 或 source id

不在 v1 應用層防護範圍、必須靠 DDS 存取控制處理的能力（見 [SROS2 設定](sros2_zh.md)）：

- 直接發佈到 `/cmd_vel/verified`。該 topic 沒有簽章，下游無法分辨來源
- 直接發佈到 `/cmd_vel/raw`。signer 會替任何人簽章
- 灌送 `/cmd_vel/signed`，擠掉合法命令

## 防護機制

### 完整性

Verifier 會重建 canonical payload，重算 SHA-256 digest，並與 message 中的 `payload_digest` 比對。payload 被改動會導致 `RESULT_DIGEST_MISMATCH`。

### 真實性

Verifier 只信任 static trust store 裡啟用的 `(source_id, key_id)`。簽章驗證失敗會導致 `RESULT_SIG_INVALID`。

### Replay Protection

Replay state 以 `(source_id, key_id)` 為單位維護。重複或過舊 sequence 會導致 `RESULT_REPLAY`。
預設只接受比已接受者更大的 sequence，亂序到達的舊命令也會被拒絕。

Replay state 只在記憶體。verifier 重啟後，一律拒絕就緒時刻以前簽的命令，因此重啟前執行過的命令不能重放。
就緒前會先等 `max_future_skew_ms`（預設 100 ms）。signer 重啟後的 sequence 以目前時間為起點，不需要同時重啟 verifier。

### TTL / Age

Verifier 計算：

```text
age_ns = verifier_receive_time_ns - source_stamp_ns
```

若 `age_ns > ttl_ms * 1_000_000`，結果為 `RESULT_EXPIRED`。時間戳領先 verifier 超過 `max_future_skew_ms` 也是
`RESULT_EXPIRED`，所以 signer 與 verifier 的時鐘必須同步在 100 ms 內。

系統時鐘倒退超過 `max_future_skew_ms` 時，倒退前已到達的時間以前簽的命令一律拒絕。時鐘倒退 D 秒，合法命令就會停擺約 D 秒；
重啟 verifier 可以立即恢復，但重啟前請確認時鐘已經正確。

Signer 會丟棄在 DDS 與佇列中停留超過 `ttl_ms` 的 raw 命令，依據是 DDS 的 source timestamp。這個時間沒有簽章，
由發佈端提供，只能防止延遲，不能防止偽造。

### Namespace

簽章綁定 `command_scope`，給 `/robot_a` 的命令不會被 `/robot_b` 接受。兩台機器人若使用相同的 scope（包含都在根 namespace）
又共用金鑰，仍會互相接受命令。每台機器人應使用自己的金鑰。

### 參數

兩個節點在啟動後拒絕所有參數變更，包含 `use_sim_time`。要變更請重啟節點。

### Trust store

Verifier 每秒檢查一次檔案，停用或移除金鑰約 1 秒內生效。檔案無法讀取或內容有誤時不信任任何金鑰，直到修好為止。
重複的 `(source_id, key_id)`、未知欄位、非布林的 `enabled` 都視為錯誤。換鑰時請使用新的 `key_id`。

## 已知限制

- signer 時鐘超前且訊息被扣住時，命令最久可在實際經過 `ttl_ms` + 100 ms 後被接受。加上簽章前可停留 `ttl_ms`，
  從操作端送出到執行最長接近 `2 * ttl_ms`，再加時鐘誤差。
- verifier 停止期間時鐘倒退，重啟後的 verifier 無法察覺。設定 `clock_state_path` 可以記住上次的時間，最多有約 1 秒缺口。
  這會每秒同步寫入一次磁碟，可能增加延遲尾端，所以預設關閉。
- `use_sim_time: true` 時，時間由 `/clock` 決定，能發佈 `/clock` 的人就能控制 TTL。只用於模擬。
- 兩個 verifier 同時執行時，每筆命令會發佈兩次。verifier 只會在日誌警告。
- `header` 不在簽章範圍內，不可用於判斷。

## 非目標

v1 不防護：

- payload confidentiality
- DDS discovery metadata exposure
- network-level traffic analysis
- private key theft after host compromise
- dynamic key rotation
- Sybil identity management
- denial of service

## 安全注意事項

- demo keys 只適合教學與測試。
- private key 必須留在 signer 端。
- trust store 應由部署者明確管理。
- 正式系統仍應搭配 DDS-Security、網路隔離、主機安全與金鑰管理。
