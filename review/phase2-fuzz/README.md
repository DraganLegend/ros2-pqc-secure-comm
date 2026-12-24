# canonical binary 與 verifier 的 property-based test 與 fuzzing

- 日期：2026-12-23。產品基準：`b15ff2d`，未修改 `src/`、`.github/`。
- 發現編號（P1-xx）沿用 `claude/project-thread-hq6jfd` 的 `review/PHASE1-REPORT.md`。
- 用語：**PROVEN** 指有本次實際輸出；**NOT PROVEN** 指證據不足；**未執行** 指沒有做。

## 修復後的模型改動（2026-12-23，步驟 B）

以下內容針對修復後的產品；本節以外的文字與 `output-2026-12-23/` 都是修復前（`b15ff2d`）的紀錄，未改寫。

規則先寫進 `docs/message_spec_zh.md`「接受條件」，模型再依文件改。每一項都是改嚴，沒有放寬：

| 模型或測試架 | 修復前 | 修復後 |
|---|---|---|
| 未來時間戳（P1-03） | 一律接受 | 領先超過 100 ms 為 EXPIRED，並用掉該序號；邊界另由 V8 檢查，時間到後重送由 V11 檢查。V1 的「移除被拒訊息」因此保留這類訊息 |
| 就緒時刻（P1-07） | 不檢查 | 不晚於就緒時刻為 EXPIRED；V9 檢查邊界，L4 以真實節點檢查 |
| 時鐘跳動（P1-03） | 不檢查 | V10：任意跳動下，實際經過 TTL + 100 ms + signer 領先量（最多 100 ms）後不再接受，不使用參考模型。V12：倒退前簽的命令之後一律不接受 |
| 重放視窗（P1-05） | 預設 64 | 預設 1；1、2、3、64 仍各自比對 |
| NaN、Inf（P1-22） | 原樣轉送 | SCHEMA_ERROR。V2 的原訊息必須被接受，因此改用有限值；V1、V3 與 fuzz 仍產生 NaN、Inf |
| 模擬時鐘 | 只有系統時鐘 | `Bench` 另外提供單調時鐘，並把就緒時刻設為 0，因為模擬時間與真實啟動時間無關 |

突變檢查加了 9 個針對新規則的突變。

### 低度項修復後（2026-12-24）

| 模型或測試架 | 改動 |
|---|---|
| TTL 上限（P1-25） | EXPIRED 的門檻改為 `min(ttl_ms, max_ttl_ms)`。真實節點測試把上限調高，因為它們需要長 TTL 來分辨就緒時刻；上限由 V1、V4 檢查 |
| 時間戳格式（P1-32、P1-34） | 負數或 `nanosec` ≥ 10^9 一律 SCHEMA_ERROR。原本負數允許三種代碼。V6 由預期失敗改為一般測試 |
| 發佈前的 age（P1-26） | V13：驗章期間經過的時間也計入 |
| 過期命令與例外 | V15：過期命令不會用掉序號。V16：注入例外時回報 INTERNAL_ERROR 且不發佈。改動後突變檢查漏掉這兩種錯誤，因此補上 |
| 一對多 | V17：設定 `robot_id` 後，命令與事件都輸出到自己的 topic。突變檢查另加 2 個，總共 45 個 |
| 事件名稱（P1-35） | 模型以 Unicode 類別獨立描述清理規則；V14 檢查長度與不可見字元 |

仍是預期失敗：V7（`age_ns` 對 100 ms 內的未來時間戳回報 0，欄位型別無法表示負值）、L2（無法解碼的封包沒有事件）、L3（字串附加 NUL，三個欄位）。
突變檢查另加 8 個突變。

## 結論

1. **canonical 編碼與驗證判定沒有找到新的反例。** 在下列樣本內，每一筆被接受的訊息都是合法簽章、未過期、未重放，且發佈內容逐位元相同。
2. **三項文件性質不成立，都是已知發現：** P1-03、P1-32、P1-34。它們以 `xfail(strict=True)` 保留，沒有放寬性質。
3. **新發現 N-01（尚未反駁）：** 閒置節點偶爾不回應 SIGTERM。不含產品程式碼的節點也會發生。
4. **這不代表系統安全。** fuzz 只涵蓋下列輸入與環境，沒找到問題不等於沒有問題。

## 執行

正式輸出在 `output-2026-12-23/`，由 commit `a86692b` 的程式產生。之後只改了 `live.py` 的收尾與突變檢查的篩選參數，
受影響的節點 property 與該突變已重跑（`rerun_*.txt`）。

```bash
review/env/setup.sh                             # 建立審查映像（只需一次）
review/phase2-fuzz/run.sh tests    <輸出目錄>    # 約 2 分 45 秒
review/phase2-fuzz/run.sh mutation <輸出目錄>    # 約 3 分鐘
SEED=123 EXAMPLES=5 review/phase2-fuzz/run.sh tests   # 換 Hypothesis seed、property 樣本數乘 5
```

`EXAMPLES` 不影響 Atheris 與節點 CDR fuzz 的筆數；那兩者寫在 `run.sh`。節點 property 每次最多約 390 個 example。

重播反例：

| 工具 | 方式 |
|---|---|
| Hypothesis | 失敗訊息會印出最小反例與 `@reproduce_failure(...)`，貼到該測試上；或用相同 `--hypothesis-seed` |
| Atheris | `in_container.sh python3 fuzz_atheris.py <模式> <反例檔>` |
| 節點 CDR | `in_container.sh python3 live_cdr_fuzz.py 0 0 <反例檔>` |

CDR 反例不含金鑰或簽章，換一把金鑰仍可重播（做法見 `wire.py`）。金鑰只在容器內產生。

## 工具

| 工具 | 版本 | 選擇理由 |
|---|---|---|
| Hypothesis | 6.168.5 | 最後支援 Python 3.10 的版本。當日最新的 6.177.3 需要 3.11 以上 |
| Atheris（libFuzzer） | 2.3.0 | 最後提供 cp310 wheel 的版本，3.x 只有 cp311 以上 |
| coverage | 7.16.2 | 最後支援 3.10 的版本 |
| pytest | 6.2.5 | 審查映像原有 |

**是否有 coverage 引導：**

| 測試 | 引導方式 |
|---|---|
| Atheris `sequence`、`cdr` | 有，但只涵蓋產品的 Python 模組。CDR 解碼器（Fast CDR）與 liboqs 是未加 instrumentation 的 C/C++ |
| Atheris `canonical` | 實質上沒有。編碼函式幾乎沒有分支，所以改用自訂 mutator 產生隨機輸入 |
| 節點 CDR fuzz | 沒有。以固定 seed 隨機突變，另重播 Atheris 找到的 corpus |
| Hypothesis | 沒有。由策略產生，失敗時縮小反例 |

## 性質與結果

期望值來自 `spec.py`，只依文件撰寫，不匯入產品模組。簽章是否合法由測試端的簽章紀錄判斷，不呼叫 liboqs 驗章。

### canonical binary（`TwistAdapter`）

| 編號 | 性質 | 樣本 | 結果 |
|---|---|---:|---|
| C1 | 逐 byte 等於獨立的規格編碼器 | 4,000；另 Atheris 400,000 | 通過 |
| C2 | 相同輸入得到相同 bytes | 2,000 | 通過 |
| C3 | 可由獨立解碼器完整還原，所以編碼是單射 | 4,000；另 Atheris 400,000 | 通過 |
| C4 | 任一欄位改變，bytes 必定改變（六個速度分量分開算） | 4,000 | 通過 |
| C5 | 相鄰字串間搬移字元，bytes 必定不同 | 2,000 | 通過 |
| C6 | 超出寬度的整數會被拒絕，不截斷 | 1,000 | 通過 |
| C7 | 無法以 UTF-8 表示的字串會被拒絕 | 1,000 | 通過 |
| C8 | 長字串邊界，最長 4 MiB | 20 | 通過 |

輸入包含 ±0、次正規數、±Inf、quiet 與 signaling NaN、空字串、NUL、非 BMP 字元，以及各整數型別的極值。

### verifier 決策邏輯（未修改的 callback，可控時鐘，不經 DDS）

| 編號 | 性質 | 樣本 | 結果 |
|---|---|---:|---|
| V1 | 訊息序列的每個判定、事件與發佈都符合參考模型；移除被拒訊息後，其餘結果不變 | 600 段；另 Atheris 100,000 段、264,436 筆訊息 | 通過 |
| V2 | 簽章後改動單一受保護欄位就不發佈，之後原訊息仍被接受 | 1,500 | 通過 |
| V3 | 沒有私鑰的任意訊息一律拒絕，恰好一個事件，之後仍能處理合法訊息 | 1,500 | 通過 |
| V4 | age 等於 TTL 接受，多 1 ns 拒絕 | 1,500 | 通過 |
| V5 | `ReplayWindow` 符合不淘汰序號的參考模型 | 1,500 段 | 通過 |
| — | 任意 CDR bytes 解碼後符合參考模型，且不影響後兩筆合法訊息 | Atheris 240,000 | 通過，其中 169,280 筆無法解碼 |
| V6 | 改寫 `source_stamp` 欄位應被拒絕 | 1（第一筆就失敗） | **失敗：P1-32** |
| V7 | `age_ns` 應為接收時間與 source stamp 的差 | 1（第一筆就失敗） | **失敗：P1-03** |

最小反例：V6 為 `(sec-1, nanosec+10^9)`；V7 為比現在早 1 ns 的未來時間戳，即 stamp = now + 1 ns，`age_ns` 回報 0。

### 真實節點（未修改的 `verifier_node` 執行檔，經 Fast DDS）

| 編號 | 性質 | 樣本 | 結果 |
|---|---|---:|---|
| L1 | 只有合法、未過期、未重放的訊息出現在 `/cmd_vel/verified`，內容與順序正確 | 500 段、2,761 筆訊息 | 通過 |
| — | 畸形 CDR 不會使節點結束，也不影響下一筆合法訊息 | 隨機 12,000 筆，另重播 corpus 194 筆 | 通過；RSS 70 → 71 MiB |
| L2 | 每次收到訊息都要發出一筆事件 | 1 | **失敗：P1-34**，無法解碼的封包沒有事件 |
| L3 | 字串欄位在 wire 上附加 NUL 與任意 bytes 應被拒絕 | 3 | **失敗：P1-32** |

節點 CDR fuzz 中有 5,632 筆無法解碼，其餘才進入 callback。被接受的突變共 353 筆，全部可歸類：229 筆只動到未受保護的部分，124 筆屬於 P1-32，沒有無法歸類者。

已知失敗的實際輸出在 `output-2026-12-23/tests/known_failures_*.txt`（關閉 `xfail` 執行，2 + 4 筆失敗）。

### 模型依文件接受、因此不會標成失敗的行為

- **P1-03：** 文件公式 `age_ns = receive - source_stamp` 對未來時間戳得到負值，不算過期，所以模型也接受。只有 `age_ns` 回報值列為失敗（V7）。
- **P1-05：** 文件只拒絕「重複或過舊」的序號，視窗內亂序到達屬於合法。
- **P1-22：** 文件沒有禁止 NaN 與 Inf。測試只確認它們被簽章綁定並原樣傳遞，不代表這樣做是安全的。
- **P1-33：** 文件的 canonical 欄位不含 `header`，所以改動 `header` 仍應接受。
- **負時間戳（P1-34）：** 文件沒有規定代碼，模型只要求拒絕。
- `source_stamp_ns` 的整數寬度文件沒有寫明，規格編碼器採用現行的 64 bits。這一點不是獨立驗證。

## 新發現，尚未反駁

### N-01 閒置節點偶爾不回應 SIGTERM（低）

- **現象，PROVEN：** 送出 SIGTERM 後 10 秒仍未結束，之後收到一筆訊息就會結束。

| 節點 | 閒置時 | 送 SIGTERM 前剛處理過訊息 |
|---|---:|---:|
| 未修改的 `verifier_node` | 2 / 350 | 0 / 50 |
| 最小 rclpy 節點，不含產品程式碼 | 3 / 350 | 0 / 50 |

- **位置：** 卡住時的 Python 堆疊停在 `rclpy/executors.py:681`（`_wait_for_ready_callbacks`），由 `verifier_node.py:171` 的 `rclpy.spin(node)` 進入。
- **判讀：** 對照組同樣發生，所以不是 verifier 邏輯造成。根因是否為 rclpy 的訊號競爭：NOT PROVEN。
- **影響：** 沒有命令輸入時，監管程式可能要等到強制終止逾時才能重啟節點。產品的 launch 或 systemd 情境：未執行。
- **5 次中有 4 次**確認收到訊息後結束；第 1 次是舊版腳本，直接取了堆疊。SIGTERM 時持續有訊息流入的情況：未執行。
- **重現：** `in_container.sh python3 sigterm_probe.py {verifier|plain} {idle|traffic} 次數`；輸出在 `output-2026-12-23/sigterm/`。

## 突變檢查

在容器內的暫存副本植入 26 個錯誤（編碼 9、驗證 12、重放視窗 4、trust store 1）：

| 工具 | 抓到 |
|---|---:|
| property（canonical 與決策邏輯） | 26 / 26 |
| Atheris 三個 target 合計 | 22 / 26 |
| 真實節點 property | 15 / 26 |
| 真實節點 CDR fuzz | 12 / 26 |

控制組（不改）沒有誤報。只有 property 測試抓到的有 4 個：編碼：字串以 replace 容錯、視窗：最高序號改記最後一筆、視窗：下界差一、視窗：不分 key_id。
第一輪中「長度用字元數」的真實節點 property 欄出現一次測試架錯誤：測試本身通過，但節點沒有回應 SIGTERM（見 N-01）。
修正收尾程式後單獨重跑，結果在 `mutation/rerun_length_mutant.txt`。`mutation_0.txt` 的 `exit=1` 就是這次錯誤，保留未改。

每個突變只給少量樣本，表示偵測能力的下限。重放視窗的部分錯誤只有 property 測試抓到，所以不能只跑 fuzz。26 個突變是人工挑選的，不是完整的 mutation score。

## 程式碼涵蓋

`verifier_node.py` 83%、`twist_adapter.py` 100%、`replay_window.py` 95%、`key_store.py` 79%（以 0.2 倍樣本的 property 測試量測）。
未涵蓋的主要是 `main()`、初始化失敗、trust store 格式錯誤，以及該次小樣本沒有走到的例外分支；完整樣本有走到例外分支（`INTERNAL_ERROR` 有計數）。

## 測試架注意事項

- `/cmd_vel/verified` 與 `/pqc/verify_event` 的相對順序沒有保證。每批最後送一筆獨立身分的哨兵，兩個 topic 都看到它才比對。
- 每批最多 9 筆，低於 verifier 的佇列深度 10，避免把 P1-15 的丟棄誤判成錯誤。
- RTPS 會把 payload 補齊到 4 bytes。開發時曾因此出現一次「測試端無法解碼、節點卻能解碼」的假反例；現在測試端先補齊再送。
- 0 至 3 bytes 的封包沒有送給節點，因為會卡住測試端自己的 writer（第 1 階段已記錄）。

## 限制與未執行

- 只有 x86_64、單機、單一 DDS 實作（Fast DDS）。arm64、跨主機、實機、其他 RMW、SROS2：未執行。
- 沒有 fuzz liboqs 或 Fast CDR 的 C/C++ 內部，也沒有用 ASan/UBSan。記憶體錯誤只有在造成崩潰時才看得到。
- 真實節點使用真實時鐘，只測離 TTL 邊界 3 秒以上的 age；精確邊界只在決策邏輯層測過。
- 每個 fuzz 工作約 20 至 45 秒，屬於短時間執行。Atheris `sequence` 結束前仍偶有新 feature，較長時間的執行可能有新結果。
- 沒有 fuzz signer、trust store 解析與執行中的參數變更。
