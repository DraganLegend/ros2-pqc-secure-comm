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

事件中的 `age_ns` 是收到訊息時的值：

```text
age_ns = verifier_receive_time_ns - source_stamp_ns
```

驗章後會重新讀取時間、再算一次 age，處理中的停頓也計入。若超過 `min(ttl_ms, max_ttl_ms)`，結果為 `RESULT_EXPIRED`。`max_ttl_ms`（預設 1000）是 verifier 的參數，限制 signer 誤設
或設定遭竄改時的影響；signer 需要更長的 TTL 時，兩端都要調整。時間戳領先 verifier 超過 `max_future_skew_ms` 也是
`RESULT_EXPIRED`，所以 signer 與 verifier 的時鐘必須同步在 100 ms 內。
因領先而被拒的命令仍會用掉它的 sequence，時間到了也不能重送。

系統時鐘倒退超過 `max_future_skew_ms` 時，倒退前已到達的時間（再加 `max_future_skew_ms`）以前簽的命令一律拒絕。

Signer 會丟棄在 DDS 與佇列中停留超過 `ttl_ms` 的 raw 命令，依據是 DDS 的 source timestamp。這個時間沒有簽章，
由發佈端提供，只能防止延遲，不能防止偽造。commander 與 signer 在不同主機時也必須對時：commander 的時鐘慢超過 `ttl_ms`，
命令會全部被丟棄；時鐘偏快，則會少算同樣長度的延遲。

### 時鐘異常時的停擺與復原

時鐘不一致時，節點無法分辨「合法的新命令」與「被扣住的舊命令」，因此選擇不放行：

| 情況 | 停擺多久 | 復原方式 |
|---|---|---|
| commander 時鐘慢超過 `ttl_ms` | 直到對時 | 校正 commander 的時鐘 |
| verifier 時鐘倒退 D 秒，包含「短暫超前 D 秒後校正」 | 約 D 秒 | 確認時鐘正確後，停止 verifier、刪除時鐘狀態檔（啟動日誌會印出路徑），再啟動。與 signer 同機時**只重啟 verifier**；整機重開過就同時改用新的 `key_id` |
| signer 時鐘超前 D 秒 | 直到對時 | 校正時鐘；signer 不必重啟，也請不要重啟。`app_sig.launch.py` 會在 signer 異常結束後自動重啟它，那時就是下一列的情況 |
| signer 時鐘超前 D 秒，校正後又重啟 signer | 約 D 秒 | 改用新的 `key_id`，並從 trust store 移除舊的。這是最安全的做法 |

重啟 verifier 也能解除最後一種停擺，但它會忘記用過的 sequence。若有人錄下超前期間簽的命令，時間到了就能執行，
所以有這種疑慮時請換 `key_id`。signer 與 verifier 同機、時鐘曾短暫超前時也一樣：兩端都重啟並刪除時鐘狀態檔，超前期間錄下的命令就可能執行。

verifier 的時鐘落後 D 秒時，正常命令看起來都像來自未來。日誌會提示兩種可能，請兩邊都檢查。
開機後尚未對時的主機若收到重送的舊錄音，正常命令會停擺到對時為止。

### 沒有時鐘電池、也不能網路對時的機器人

這種機器人每次開機，時鐘都會回到較早的時間，與「倒退後重放舊命令」無法分辨。所以 verifier **每次開機後都拒收所有命令，直到時鐘追上過去
到達的最晚時間**；每次運作時間相近的話，可能一直無法動作。請依序選擇：

1. 加裝時鐘電池，或開機後先對時再啟動。
2. 兩者都做不到時，才把 `clock_state_path` 設為空字串關閉這項檢查。代價是能錄下網路封包的人，可以在重開機後重放以前的命令。

其他機器人不要關閉。

### Namespace

簽章綁定 `command_scope`，給 `/robot_a` 的命令不會被 `/robot_b` 接受。兩台機器人若使用相同的 scope（包含都在根 namespace）
又共用金鑰，仍會互相接受命令。

### 一對多與群組

一個 signer 可以對多台機器人。用兩個 verifier 參數區分，預設都是節點的 namespace：

| 參數 | 意義 | 設定 |
|---|---|---|
| `command_scope` | 接受哪一組的命令，受簽章保護 | 同一群組的 signer 與 verifier 相同 |
| `robot_id` | 這台機器人自己的輸出 | 每台不同。命令發佈到 `/<robot_id>/cmd_vel/verified`，事件在 `/<robot_id>/pqc/verify_event` |

- **預期的多台**：各有自己的輸出，不會互相執行，也不會報錯。
- **意外的重複**：同一個輸出有兩個以上的發佈者時，verifier 會報錯，但不會停止，因為任何節點都能藉由多開一個發佈者讓它停擺。
- 同在一個 DDS domain 又沒有設定 `robot_id` 的多台機器人，會輸出到同一個 topic，每台都會執行所有 verifier 的命令。

只控制單一機器人時，每台使用不同的 raw topic 與 signer：signer 與 verifier 的 `topic_name` 都設為例如 `/robot1/cmd_vel/raw`。
不可只靠 signer 的 namespace 區分，因為所有 signer 預設都訂閱同一個 `/cmd_vel/raw`。

跨機器人重放（攔下給 A 的命令，再送給 B）：

- 不同群組或不同 `topic_name`：B 拒絕，共用金鑰也一樣。
- 同一群組：B 原本就該執行這個命令，所以會接受，但只能一次，而且限於命令過期之前。每台各自記錄用過的 sequence，不會互相通知。
  能攔截網路封包的人可以讓部分機器人晚收到或收不到，所以群組內的動作不可假設彼此同步。
- 簽章不含 `robot_id`。只該由一台執行的命令，不可用群組 scope 簽章。

不同用途或不同操作者應使用不同金鑰。所有機器人的時鐘都要與 signer 同步在 100 ms 內。

### 參數

兩個節點在啟動後拒絕所有參數變更，包含 `use_sim_time`。要變更請重啟節點。

### Trust store

Verifier 每秒檢查一次檔案，停用或移除金鑰約 1 秒內生效。檔案無法讀取或內容有誤時不信任任何金鑰，直到修好為止。
重複的 `(source_id, key_id)`、未知欄位、非布林的 `enabled` 都視為錯誤。換鑰時請使用新的 `key_id`。
啟動時檔案不存在也一樣，檔案出現後約 1 秒內開始接受命令。signer 缺少私鑰時同樣每秒重試，期間不簽章。

store、已啟用的公鑰或它們所在的目錄若可被其他使用者寫入，或私鑰可被其他使用者讀取，節點會在日誌警告，但仍會繼續執行。

### 節點異常結束

`app_sig.launch.py` 會在 signer 結束約 1 秒後重新啟動它，正常結束也一樣；verifier 不會自動重啟，因為重啟會忘記用過的 sequence。
**不可用結束 signer 行程當作停車手段**：重啟後只要還有節點發佈 `/cmd_vel/raw`，機器人就會繼續動。停車請送出停止命令，或停止整個 launch。
沒有新命令時，verifier 不會代為送出停止命令，馬達端仍必須自己設定逾時停止。

## 已知限制

- 兩端時鐘都在容許範圍內時，被扣住的命令最久可在簽章後 `ttl_ms` + 200 ms 內被接受（signer 領先與未偵測的小幅倒退各 100 ms）。
  加上簽章前可停留 `ttl_ms`，從操作端送出到執行最長接近 `2 * ttl_ms` + 200 ms。
- signer 時鐘超前 F 秒，而且命令被扣住、verifier 從未收到它或更新的命令時，該命令可在約 F 秒後被執行。verifier 無從得知它的存在。
- 停頓後佇列中的命令若已超過 `ttl_ms` 會被丟棄，包含最後一筆停止命令。馬達端必須自己設定逾時停止。
- verifier 停止期間時鐘倒退，重啟後的 verifier 靠時鐘狀態檔察覺。缺口是存檔週期（1 秒）加上磁碟寫入時間。檔案預設在 `~/.ros/ros2_pqc/`（有設定 `ROS_HOME` 時在該目錄下），每秒寫入一次；
  剛好碰到寫入的命令會變慢，在雲端主機上中位約 0.5 ms、觀察到的最大約 1.0 ms，沒有遺失；SD 卡與 eMMC 未量測。
  檔案若無法寫入、遺失、損毀（會有錯誤日誌），或放在會被重建的容器內（包含 `docker run --rm`），倒退前錄下的命令就可以重放。
  檔名依 `robot_id` 與 `ROS_DOMAIN_ID` 區分；只用 ROS remap 區分輸出的兩個 verifier 會共用同一個檔案，請改用 `robot_id` 或各自設定路徑。
  `clock_state_path` 可改位置，設為空字串則關閉。模擬時間下預設不使用。
- `use_sim_time: true` 時，時間由 `/clock` 決定，能發佈 `/clock` 的人就能控制 TTL。只用於模擬。
- 兩個 verifier 的 `robot_id` 相同時，每筆命令會發佈兩次。verifier 只會在日誌報錯。
- `header` 不在簽章範圍內，不可用於判斷。
- 能改寫封包的人可以在字串欄位後附加 NUL 與任意 bytes，ROS 2 解碼時會截掉，簽章仍有效。命令、時間與 sequence 不受影響。
- 簽章沒有加上用途標記（domain separation），所以這把私鑰不可用於其他協定。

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
