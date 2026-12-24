# 節點重啟後的狀態：對抗式審查報告

日期 2026-12-23。產品程式碼基準 `b15ff2d`，未修改。範圍只有重啟與 crash 後的狀態，其他五項由別的討論串處理。

## 結論

序號、重放視窗與啟動時載入的設定都只在記憶體中，signer 與 verifier 之間也沒有 session 或 epoch 概念。後果有三個：

1. 只重啟 signer，新指令會全部被當成重放拒收，直到新序號超過舊的最高值。停擺時間約等於重啟前的運行時間（R-01）。
2. 重啟 verifier 會清空重放視窗。預設 TTL 500 ms 下，已執行過的指令可被重放並再執行一次（R-02）。
3. 若 verifier 重啟時系統時鐘又落後，TTL 與重放視窗同時失效，舊錄製訊息全部通過（R-03）。

| 編號 | 發現 | 嚴重度 | 判定 |
|---|---|---|---|
| R-01 | 只重啟 signer 造成與先前運行時間等長的拒收 | 高 | PROVEN |
| R-02 | 重啟 verifier 後，TTL 內的已執行指令可重放 | 中 | PROVEN |
| R-03 | verifier 重啟且時鐘落後時，任意舊訊息可重放 | 高（有前提） | PROVEN（以位移 ROS clock 模擬）；實機未執行 |
| R-04 | 舊 session 的一筆高序號訊息可阻擋新 session | 中 | PROVEN |
| R-05 | 新舊 verifier 重疊執行時，每筆指令執行兩次 | 中 | PROVEN |
| R-06 | `kill -9` 後，預設傳輸下新節點可能一直無法通訊 | 中 | 現象 PROVEN；根因 NOT PROVEN |
| R-07 | 啟動時缺金鑰檔，節點存活但永久不工作 | 低 | PROVEN |
| R-08 | 換鑰與停用金鑰的生效時機不一致，須重啟才完成 | 中 | PROVEN |
| R-09 | signer 重啟後，拒收期間仍可能零星放行指令 | 低 | PROVEN |
| R-10 | signer crash 後不重生，下游也收不到停止指令 | 低 | PROVEN（限 repo 的 launch） |
| R-11 | SIGTERM 正常停止時以離開碼 1 結束 | 資訊 | PROVEN |

嚴重度是審查者的判斷，依據是「不需攻擊者就發生」與「是否讓指令被錯誤執行」。

## 重現

```bash
review/env/setup.sh                      # 只需一次
review/restart/run.sh                    # 全部情境，約 6 至 8 分鐘
review/restart/run.sh r1a r2a2 r4        # 只跑指定情境，會同時執行
```

完整輸出在 [results-2026-12-23.txt](results-2026-12-23.txt)，以下引用皆出自該檔，另有註明者除外。情境定義在 [scenarios.py](scenarios.py)。
測試啟動真正的 `signer_node` 與 `verifier_node` 執行檔，只從 topic 觀察與重送。攻擊者能力符合 `docs/threat_model_zh.md` 所列的「重送舊訊息」。

與傳輸層無關的情境改用只走 UDP 的 Fast DDS 設定，避免 R-06 的現象混入。表中「預設傳輸」表示沒有改設定。
時間量測來自單一容器、4 vCPU，不代表機器人實機。

## 哪些狀態會保存

| 狀態 | 位置 | 重啟後 |
|---|---|---|
| signer 序號 | `signer_node.py:46` 初始化，`:113` 遞增 | 歸 0 |
| 重放視窗 | `verifier_node.py:52`、`replay_window.py:18` | 清空 |
| 私鑰 | `signer_node.py:53`，只在啟動時讀 | 重新讀檔 |
| trust store 條目 | `verifier_node.py:55`，只在啟動時讀 | 重新讀檔 |
| 公鑰內容 | `key_store.py:80`，每筆訊息都讀檔 | 不受重啟影響 |

## 發現

行號前的檔名省略路徑：`signer_node.py`、`verifier_node.py`、`replay_window.py`、`key_store.py` 分別位於 `src/ros2_pqc_signer/`、`src/ros2_pqc_verifier/`、`src/ros2_pqc_crypto/` 下的同名套件目錄。

### R-01 只重啟 signer，造成等長的拒收

- **位置**：`signer_node.py:46`；`replay_window.py:23-29`；`verifier_node.py:141-143`
- **前提**：signer 重啟，verifier 沒有重啟。不需要攻擊者。
- **機制**：設舊的最高序號為 H。新序號從 0 開始，`<= H-64` 的低於視窗下限，其餘到 H 為止的已在已接受集合中，因此 0 到 H 全部拒收，從 H+1 恢復。
- **何時開始**：新 signer 的第一筆訊息就被拒收。
- **持續多久**：H+1 筆，歷時約 (H+1)/發送頻率。只取決於累計筆數，和重啟方式無關。
- **如何恢復**：等序號超過 H，或重啟 verifier。後者立即恢復，但會打開 R-02。
- **影響**：控制指令全部中斷。依公式推算，以 20 Hz 運行 1 小時後重啟 signer，約停擺 1 小時（推算，未實際跑 1 小時）。
- **重現**：`review/restart/run.sh r1a r1b r1c r1d r1e`

| 情境 | H | 結束方式 | 拒收筆數 | 首次恢復 | 拒收歷時 | (H+1)/rate |
|---|---|---|---|---|---|---|
| r1a，20 Hz | 200 | SIGKILL | 201 | seq 201 | 10.09 s | 10.05 s |
| r1b，50 Hz | 400 | SIGKILL | 401 | seq 401 | 8.12 s | 8.02 s |
| r1c，20 Hz | 30（小於視窗） | SIGKILL | 31 | seq 31 | 1.44 s | 1.55 s |
| r1d，20 Hz，預設傳輸 | 100 | SIGINT | 101 | seq 101 | 4.96 s | 5.05 s |

歷時略短於公式，是因為啟動時 signer 佇列中積了幾筆 raw 訊息，會一次處理完。
r1e：signer 重啟後 `{'REPLAY': 20}`，再重啟 verifier 後 `{'OK': 20}`。

- **可推翻的證據**：在視窗沒有缺號、verifier 未重啟時，新 signer 送出的 0 到 H 任一筆得到 `RESULT_OK`；或找到會保存序號的設定。
- **可能的反駁**：威脅模型把 DoS 列為非目標。但此處沒有攻擊者，屬於一般重啟下的可用性缺陷，README 的 Known Limitations 也沒有提到。

### R-02 重啟 verifier 後，TTL 內的已執行指令可重放

- **位置**：`verifier_node.py:52`（視窗只在記憶體）、`:138-141`；`config/signer.yaml:8`（TTL 500 ms）
- **前提**：攻擊者可在 `/cmd_vel/signed` 旁聽並發布；verifier 重啟並在訊息 TTL 到期前就緒。
- **影響**：舊 verifier 已接受並執行的指令，由新 verifier 再次發布到 `/cmd_vel/verified`。每筆訊息在每次重啟後最多多執行一次，且年齡不超過 TTL（未考慮時鐘誤差，見 R-03）。
- **重現**：`review/restart/run.sh r2a r2a2`、`run.sh r2b r2a3`、`run.sh r2c`

攻擊者每 5 ms 重送最後一筆已接受的訊息：

| TTL | 傳輸／結束方式 | 就緒時間中位數 | 重放成功 |
|---|---|---|---|
| 500 ms（預設） | UDP，SIGKILL | 0.296 s | 15/15（前一次執行 12/15） |
| 500 ms（預設） | 預設傳輸，SIGINT | 0.471 s | 2/15（前一次執行 4/15） |
| 500 ms（預設） | 預設傳輸，SIGKILL | 1.317 s（6 次中只有 2 次在 1.5 s 內就緒） | 0/6 |
| 1000 ms | 預設傳輸，SIGINT | 0.504 s | 8/8 |
| 5000 ms | UDP，SIGKILL | 0.344 s | 6/6 |

「前一次執行」是正式重跑前以相同情境跑的一次，輸出沒有保存成檔案。
預設設定下能否成功，取決於重啟是否快於 500 ms。本測試在程序結束後立刻啟動新的，監管程式若有重生延遲，成功率會降低。

- **可推翻的證據**：兩次 `RESULT_OK` 其實來自序號相同但 `source_stamp` 不同的訊息；或 `/cmd_vel/verified` 沒有重複的 `linear.x`。測試中的 `linear.x` 是全程唯一的編號。

### R-03 verifier 重啟且時鐘落後，任意舊訊息可重放

- **位置**：`verifier_node.py:88-90`，`age_ns = max(0, now_ns - source_stamp_ns)`，來自未來的時間戳會變成年齡 0；加上 `:52` 的視窗清空
- **前提**：verifier 重啟，且當時系統時鐘早於錄製時間，例如沒有 RTC 電池的主機開機後尚未完成 NTP 同步。攻擊者持有合法錄製訊息。
- **影響**：錄製訊息不論多舊都會通過，TTL 與重放視窗同時失效。之後新 signer 也會被舊的高序號擋住（R-04）。
- **重現**：`review/restart/run.sh r4`，TTL 為預設 500 ms，重放約 5 秒前的 101 筆：

| 時鐘 | verifier | 結果 |
|---|---|---|
| 正常 | 未重啟 | EXPIRED 101 |
| 倒退 1 小時 | 未重啟 | REPLAY 101 |
| 正常 | 已重啟 | EXPIRED 101 |
| 倒退 1 小時 | 已重啟 | **OK 101**，`/cmd_vel/verified` 新增 101 筆 |

四組對照顯示，兩個條件缺一不可。

- **模擬方式**：[clock_shim.c](clock_shim.c) 以 `LD_PRELOAD` 替 verifier 的 ROS system clock 加位移，沒有改作業系統時鐘。真實無 RTC 硬體的開機順序：**未執行**。
- **可推翻的證據**：部署程序保證 verifier 在時鐘同步後才啟動，則此前提不成立；repo 中沒有這項要求。

### R-04 舊 session 的一筆高序號訊息可阻擋新 session

- **位置**：`replay_window.py:26-33`；`signer_node.py:46`
- **前提**：兩者都重啟，且新 verifier 先接受到一筆舊 session 訊息。這筆可以是 TTL 內的重放，也可以是舊 signer 晚一點才停止所送的正常訊息。
- **影響**：該筆序號為 H 時，新 session 的 0 到 H-64 會被拒收。視窗裡只有 H 一筆，所以 H-63 起就恢復，比 R-01 少約 63 筆。
- **重現**：`review/restart/run.sh r3a r3b r3c`

```text
[r3a] 同時重啟, 無攻擊者: {'OK': 21}
[r3a] 先重啟 verifier, 收到舊 signer 一筆, 再重啟 signer: {'REPLAY': 21}
[r3c] ttl=5000ms 重放舊 session seq=202: 接受 1 次
[r3c] 新 session 約 220 筆: {'REPLAY': 140, 'OK': 81} 首個 OK seq = 139
```

預設 TTL 500 ms（r3b）結果不穩定：正式執行接受 0 次，前一次執行接受 1 次並拒收 138 筆。原因同 R-02，取決於就緒時間。r3a 的第二行使用預設 TTL，且沒有攻擊者。

- **可推翻的證據**：新 verifier 接受 H 之後，新 session 的 0 到 H-64 仍得到 `RESULT_OK`。

### R-05 新舊 verifier 重疊執行時，每筆指令執行兩次

- **位置**：`verifier_node.py:52`、`:79`、`:147`，各實例的視窗獨立，卻發布到同一個 topic
- **前提**：滾動重啟或熱備援，兩個 verifier 同時在線。不需要攻擊者，也不需要重啟夠快。
- **重現**：`review/restart/run.sh r2d`，輸出 `重疊期間送 10 筆, /cmd_vel/verified 收到 20 筆`
- **影響**：速度指令重複通常無害；若下游依訊息計數或積分，會有影響。repo 沒有說明只能執行一個實例。
- **可推翻的證據**：文件明訂單一實例，或下游會去重。repo 內的 `verified_cmd_echo` 不會去重。

### R-06 `kill -9` 後，預設傳輸下新節點可能一直無法通訊

- **位置**：不在產品程式碼。產品與 launch 使用 Humble 預設的 Fast DDS 與共享記憶體傳輸，沒有相關設定或文件
- **前提**：節點以 SIGKILL 結束（OOM killer 也屬此類），同機使用預設傳輸。
- **重現**：`review/restart/run.sh r8a r8b r8c`、`run.sh r8d r8e`

| 結束方式 | 傳輸 | 到可通訊的時間 |
|---|---|---|
| SIGKILL | 預設 | 2.59 s 一次，其後 3 次都超過 30 s（前一次執行：5 次為 2.48 至 2.84 s，其後 2 次超過 30 s） |
| SIGINT | 預設 | 12/12，中位數 0.41 s，最大 0.76 s |
| SIGKILL | 只用 UDP | 12/12，中位數 0.41 s，最大 0.46 s |
| SIGINT | 只用 UDP | 12/12，中位數 0.36 s，最大 0.46 s |

r8e：卡住時程序仍存活且沒有錯誤紀錄。原程序等了 56.5 秒仍未恢復，另開的新程序在 10 秒內也連不上它。以 SIGINT 結束再啟動後，0.7 秒恢復。前一次執行也在第 2 次 `kill -9` 後卡住，等 56.5 秒未恢復，正常重啟後 0.8 秒恢復。
r6b 也因同一現象而中止（結果檔中的 `TimeoutError`）。

- **判定**：現象 PROVEN。改用 UDP 後消失，因此與共享記憶體傳輸有關；確切根因 NOT PROVEN。
  Fast DDS 文件說明 crash 可能使共享記憶體 port 失效，並說健康檢查會重建它（[v2.12.2 文件](https://github.com/eProsima/Fast-DDS-docs/blob/v2.12.2/docs/fastdds/transport/shared_memory/shared_memory.rst)，本映像是 Fast DDS 2.6.12，行為可能不同）。本測試沒有觀察到這樣的恢復。
- **例外**：r2a 使用 SIGINT 與預設傳輸，15 次中也有 1 次在 8 秒內未恢復，兩次執行都出現。因此「正常結束就不會發生」是 NOT PROVEN。
- **可推翻的證據**：在 Docker 之外或 arm64 實機重跑 r8a，若 SIGKILL 後都能在數秒內恢復，則此發現只限本環境。
- **與延遲長尾的關係**：重啟後最初幾筆訊息會在佇列中等待，可能使啟動階段的延遲偏高。這是線索，NOT PROVEN，交由延遲討論串判斷。

### R-07 啟動時缺金鑰檔，節點存活但永久不工作

- **位置**：`signer_node.py:52-58`、`:74-75`；`verifier_node.py:54-60`、`:109-111`
- **前提**：啟動瞬間 trust store 或私鑰不可讀，例如掛載較晚完成。
- **影響**：程序不結束，監管程式不會重啟它；檔案恢復後也不重試。signer 只在啟動時記一筆錯誤，其後靜默丟棄。兩者都是 fail closed，不會誤放行。
- **重現**：`review/restart/run.sh r5`

```text
啟動時缺 trust store: signed=20 {'INTERNAL': 20}   程序存活: True
檔案恢復, 未再重啟: signed=20 {'INTERNAL': 20}
啟動時缺私鑰: signed=0 {}                          程序存活: True
私鑰恢復, 未再重啟: signed=0 {}
```

- **可推翻的證據**：檔案恢復後，節點不重啟就自行恢復。

### R-08 換鑰與停用金鑰的生效時機不一致

- **位置**：`key_store.py:80`（公鑰每筆重讀）、`verifier_node.py:55` 與 `signer_node.py:53`（其餘只在啟動時讀）、`replay_window.py:21`（視窗以 `source_id`、`key_id` 為鍵）
- **前提**：操作者在節點執行中，以相同 `key_id` 重新產生金鑰，或把條目改為 `enabled: false`。
- **影響**：
  - 停用金鑰在 verifier 重啟前無效，已撤銷的金鑰仍被接受。這是其中的安全面。
  - 換鑰後立即全部 `SIG_INVALID`；只重啟 signer 會變成 `REPLAY`；兩者都重啟才恢復。
- **重現**：`review/restart/run.sh r5`

```text
執行中換鑰, 都不重啟: signed=20 {'SIG_INVALID': 20}
換鑰後只重啟 signer: signed=20 {'REPLAY': 20}
換鑰後兩者都重啟: signed=20 {'OK': 20}
停用金鑰, verifier 未重啟: signed=20 {'OK': 20}
停用金鑰, verifier 已重啟: signed=20 {'KEY_NOT_TRUSTED': 20}
```

- **可能的反駁**：README 已說明未實作 key rotation。但沒有說明停用金鑰需要重啟才生效。
- **可推翻的證據**：不重啟 verifier，停用後的金鑰被拒絕。此項與 trust store 討論串重疊，彙整時請合併。

### R-09 拒收期間仍可能零星放行指令

- **位置**：`replay_window.py:23-31`；`verifier_node.py:138-141`（過期訊息不登錄序號）
- **前提**：signer 重啟前，視窗的最後 64 個序號內有未被接受的缺號。
- **影響**：新 session 走到相同序號時會被放行，下游在停擺中收到幾筆孤立指令。內容是目前 signer 的合法指令，不是偽造。
- **重現**：`review/restart/run.sh r1f`

```text
重啟前: {'OK': 101, 'EXPIRED': 5} 未登錄 seq: [81, 82, 83, 84, 85] highest: 105
重啟後: {'REPLAY': 101, 'OK': 15} 放行 seq: [81, 82, 83, 84, 85, 106, 107, ...]
```

缺號是以 SIGSTOP 暫停 verifier 使訊息過期而產生。

- **可推翻的證據**：缺號在新 session 仍被拒收。

### R-10 signer crash 後不重生，下游也收不到停止指令

- **位置**：`src/ros2_pqc_bringup/launch/app_sig.launch.py:20-33`，沒有 `respawn` 或 `on_exit`
- **前提**：以 repo 的 launch 啟動，signer 以 SIGKILL 結束。
- **影響**：8 秒內 `/cmd_vel/verified` 與 `/pqc/verify_event` 都沒有新訊息，launch 繼續執行。最後一筆指令是 `linear.x = 0.2`，沒有任何歸零指令。若底盤沒有自己的逾時保護，可能維持最後速度；底盤行為**未執行**。
- **重現**：`review/restart/run.sh r7`
- **可能的反駁**：這是 demo launch，逾時保護通常屬於底盤驅動的責任。
- **可推翻的證據**：launch 自動重生 signer，或 verifier 在訊號中斷後送出停止指令。

### R-11 SIGTERM 以離開碼 1 結束

- **位置**：`signer_node.py:121-124`、`verifier_node.py:170-173`，只處理 `KeyboardInterrupt`
- **影響**：`docker stop` 或 systemd 正常停止時，會出現 `ExternalShutdownException` 與離開碼 1，監管程式可能當成失敗。SIGINT 的離開碼是 0。
- **重現**：`review/restart/run.sh r6a`
- **可推翻的證據**：SIGTERM 後離開碼為 0。

## 已檢查但沒有發現問題

| 項目 | 判定 | 依據 |
|---|---|---|
| DDS 是否把歷史訊息補送給重啟後的 verifier | PROVEN 不會 | r2e：停機期間 20 筆，TTL 60 s，補收 0 筆 |
| 重啟後的 signer 是否補簽停機期間的 raw 指令 | PROVEN 不會 | r2e：20 筆，補簽 0 筆 |
| 攻擊者以 `TRANSIENT_LOCAL` 預存訊息，等 verifier 重啟後自動送達 | PROVEN 不會 | r2f：10 筆預存，收到 0 筆；對照組直接重送得到 OK |
| 實際 durability | PROVEN 為 VOLATILE | r2f 列出四個 topic 的實際 QoS |
| verifier 未重啟時的重放 | 本測試範圍內都被拒收 | r4：REPLAY 101 |
| 時鐘正常時，超過 TTL 的重放 | 本測試範圍內都被拒收 | r4：重啟前後皆 EXPIRED 101 |
| 私鑰截斷為 0 或 1000 bytes | PROVEN fail closed | r5：簽出 0 筆，每次簽章都記錯誤 |
| 缺 trust store 時是否誤放行 | PROVEN 不會 | r5：INTERNAL 20 |
| 兩者同時乾淨重啟，且沒有舊訊息 | PROVEN 正常 | r3a：OK 21 |
| `/dev/shm` 是否隨 `kill -9` 無限累積 | NOT PROVEN | r6b：15 次由 93 檔增至 120 檔，後段趨緩，沒有測更多次 |

DDS 不補送歷史訊息，代表 R-02 需要攻擊者主動重送。這也代表停機期間的指令會靜默遺失，RELIABLE 不涵蓋這種情況。

## 未執行

arm64、跨主機、實機、真實斷電、真實無 RTC 開機、其他 RMW（例如 Cyclone DDS）、SROS2 啟用時的行為、`generate_demo_keys` 寫到一半時 crash、超過 401 筆的長時間運行。

## 修正方向（第 1 階段不實作）

最小的共同修正是在簽章內容中加入每次啟動產生的 session 識別，並讓 verifier 拒絕早於自身啟動時間的訊息。這能處理 R-01、R-02 與 R-04。R-03 還需要拒絕未來的時間戳，並在時鐘同步前不接受指令。持久化序號只能解決 R-01。這些方向都尚未驗證。
