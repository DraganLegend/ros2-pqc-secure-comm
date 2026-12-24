# 查核：fuzzing 與 property-based test 的失敗原因

- 日期：2026-12-23。查核者不是測試作者。
- 對象：`claude/project-thread-xh905u` @ `ed416eb` 的 `review/phase2-fuzz/`。沒有修改對方的測試，也沒有修改產品程式碼。
- 用語：**PROVEN** 有本次實際輸出；**NOT PROVEN** 證據不足；**未執行** 沒有做。

## 結論

1. **6 個標為預期失敗的測試，都因測試名稱所述的行為而失敗，不是環境或測試錯誤。** PROVEN。
   分類：產品缺陷 2 個（P1-32 時間欄位、P1-03），設計邊界或規格未定義 4 個（P1-34、P1-32 的三個 NUL 字串）。
2. **目前的預期失敗沒有掩蓋其他原因。** 關閉標記後重跑 20 輪，120 次失敗全部停在目標斷言。PROVEN。
   但標記寫得太寬，將來可能掩蓋，見「掩蓋檢查」。
3. **收尾出錯的突變是測試架錯誤，不是測試斷言失敗。** 未改動的產品也能重現同一個錯誤。PROVEN。
4. **會影響第 3 階段延遲量測的環境或測試架錯誤：沒有。** 依據與前提見最後一節。

其餘測試沒有失敗。未修改的 `run.sh tests` 重跑結果與對方紀錄一致：15 個工作離開碼為 0，兩個 `known_failures` 工作為預期的 1（2 + 4 筆失敗）。

## 逐項結果

產品行號指 `src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py`。

| 測試 | 最小反例 | 實際斷言與訊息 | 分類 |
|---|---|---|---|
| V6 `test_source_stamp_field_change_is_rejected_strict`（P1-32） | `k=1`：`sec-1`、`nanosec+10^9` | `test_verifier_props.py:96` `assert not event.ok` → `assert not True` | 產品缺陷（低） |
| V7 `test_age_ns_reports_the_documented_difference_strict`（P1-03） | `ahead=1`：stamp 比現在晚 1 ns | `:106` `assert event.age_ns != 0 or not event.ok` → `assert (0 != 0 or not True)` | 產品缺陷；負 age 如何回報屬規格未定義 |
| L2 `test_every_received_message_produces_an_event_strict`（P1-34） | 一筆截成 200 bytes 的封包（固定輸入） | `test_live_props.py:57` `assert len(events) == 1` → `assert 0 == 1` | 設計邊界、規格未定義 |
| L3 `test_wire_string_suffix_is_rejected_strict[schema]`（P1-32） | `payload_schema` 後加 `\0evil`（固定輸入） | `:66` `assert not events[0].ok` → `assert not True` | 設計邊界 |
| L3 `[source]`（P1-32） | `source_id` 後加 `\0evil` | 同上 | 設計邊界 |
| L3 `[key]`（P1-32） | `key_id` 後加 `\0evil` | 同上 | 設計邊界 |

L2 與 L3 是固定輸入，不是由工具縮小的反例。Hypothesis 對 V6、V7 都註明「or any other generated value」，也就是範圍內任何值都會失敗。

### 失敗原因與對照

- **V6：** `:89` 只取 `sec * 10^9 + nanosec` 的總和，沒有檢查 `nanosec` 範圍。`builtin_interfaces/Time` 註明有效範圍是 `[0, 1e9)`。
  對照：只改 `sec-1`，或總和多 1 ns，都得到 `DIGEST_MISMATCH`。因此時間值本身改不了，命令、序號與 TTL 也不變。
- **V7：** `:90` 的 `max(0, now_ns - source_stamp_ns)` 把負值變成 0，`:138` 因此不會判定過期。
  對照：早 1 ns 回報 1；同時、晚 1 ns、晚 1 秒、晚 1 小時都回報 0 且接受（TTL 500 ms）。
  文件公式會得到負值，但 `VerificationEvent.age_ns` 是 `uint64`，文件沒有說明負值怎麼回報。安全問題在於接受未來時間戳，不是回報值本身。
- **L2：** 封包在進入 callback 之前就被丟棄。`:73-78` 訂閱的是型別化訊息，解碼失敗時 rclpy `_take_subscription` 回傳 None，`:86` 不會執行。
  「0 筆事件」也可能是封包沒送到，對方的測試無法分辨，所以另做對照（各 20 次）：
  原始訂閱者 20/20 收到這 200 bytes，節點 log 有 20 行 `sequence size exceeds remaining buffer`；完整長度的同一訊息 20/20 得到 `OK`。
  `docs/message_spec_zh.md:80` 要求「每次收到 `SignedTwist`」都發事件，沒有說無法解碼的封包算不算。
- **L3：** 反序列化在第一個 NUL 截斷字串，`:100`、`:114-115` 看到的已是原值，所以節點邏輯無從分辨。
  對照：附加不含 NUL 的 `evil`，20/20 被拒（schema 為 `SCHEMA_ERROR`，另兩者為 `KEY_NOT_TRUSTED`）。發佈的命令不變。

### 因果檢查

在容器內的產品副本只加一個改動，再執行對方未修改的測試。strict 標記會讓「意外通過」顯示為 FAILED：

| 改動（只供實驗，不是修正建議） | 翻轉的測試 | 其他 5 或 3 個 |
|---|---|---|
| 拒絕 `nanosec >= 1e9` | 只有 V6 | 仍為預期失敗 |
| 拒絕未來時間戳 | 只有 V7 | 仍為預期失敗 |
| 無法解碼時發出事件 | 只有 L2 | 仍為預期失敗 |
| wire 字串含 NUL 就拒絕 | 只有 L3 的三個 | 仍為預期失敗 |

## 掩蓋檢查

**目前沒有掩蓋，PROVEN。** 20 個不同 seed、每輪 6 個測試，失敗行號只有上表的 4 個位置。

**標記太寬，PROVEN（測試缺陷，低）。** `raises=AssertionError` 也接受測試架自己的斷言。植入三種錯誤後，strict 測試仍顯示預期失敗：

| 植入的錯誤 | 實際斷言 | strict 測試 | 其他測試有沒有抓到 |
|---|---|---|---|
| V6 已修好，但多發一筆事件 | `harness.py:131` `2 events` | 仍為 XFAIL | 有：非 strict property 2 個失敗、節點 CDR fuzz 失敗 |
| 收到無法解碼的封包就結束行程 | `live.py:80` `verifier 結束，returncode=3` | L2、L3 都是 XFAIL | 有：收尾 ERROR、節點 CDR fuzz 失敗 |
| 節點就緒但不處理訊息 | `live.py:48` `探針沒有回應` | L2、L3 都是 XFAIL | 有：L1 為 ERROR |

整套測試在這三例都會變紅，但不能只看 XFAIL 數量判斷原因。`run.sh` 只核對失敗筆數（2 與 4），不核對訊息；第一例的筆數不變，只有靠其他測試才會發現。
建議作者改用專屬的例外類別，或核對失敗訊息。本次沒有修改。

## 收尾出錯的突變

對象是「編碼：長度用字元數」。原紀錄是測試 `1 passed`，之後在收尾時出現 `subprocess.TimeoutExpired`。以延遲 `rcl_shutdown` 50 ms 的方式固定觸發 N-01：

| 產品 | 延遲 | `live.py` | 結果 |
|---|---|---|---|
| 未改動 | 有 | 修正前 | 2/2 測試通過，收尾 `TimeoutExpired` |
| 突變 | 有 | 修正前 | 2/2 同上 |
| 未改動、突變 | 有 | 修正後 | 各 2/2 通過，並印出「改用 SIGKILL」 |
| 突變 | 無 | 修正前 | 8/8 通過，沒有錯誤 |

- **判定：** 錯誤與突變無關，屬於 N-01 引起的測試架錯誤。原紀錄那一次是自然發生的，沒有當時的時序紀錄，所以「那一次就是 N-01」是由相同症狀推論。
- **這個突變仍有被抓到，** 由 canonical property 與 canonical fuzz 抓到。節點 property 抓不到是正常的：它產生的 5,093 筆訊息沒有任何非 ASCII 字串，字元數等於 byte 數。
- **修正後的副作用：** 節點不回應 SIGTERM 時測試不再失敗，只印出訊息。這套測試因此不能當作 N-01 的回歸測試。
- 其餘 25 個突變沒有重跑：未執行。

## 是否影響第 3 階段延遲量測

**沒有。** 這些測試與 N-01 都沒有顯示會影響延遲量測的環境或測試架錯誤。依據：

1. 6 個預期失敗都由特製輸入觸發（未來時間戳、非正規時間、截斷封包、NUL）。正常 signer 用 `now.to_msg()` 產生時間（`signer_node.py:98-102`），固定字串也不含 NUL。
2. N-01 只在送出 SIGTERM 之後發生，那時樣本已收完。根因是關閉順序，見 `review/n01-rebuttal/REBUTTAL.md`。
3. 最壞情況也試過：舊 verifier 卡住未結束就啟動新的 verifier，3 次都是 20 筆命令各得一筆事件，舊節點在新命令到達後自行結束。本項只看事件數，沒有量延遲。

**前提，第 3 階段的量測程式要做到：**

- 每輪結束後確認節點已結束，逾時就用 SIGKILL，並讓每輪使用不同的 `ROS_DOMAIN_ID`。否則 5 次重複中可能有一次卡在收尾。
- 不要用 `age_ns` 計時。它來自系統時鐘，負值會被改成 0（`:90`），時鐘往回校正時會隱藏錯誤。

**不在本結論內：** 第 1 階段已記錄的 benchmark 缺陷（P1-18、P1-19、P1-20 與啟動時漏收命令）確實會影響量測，但不是由這批測試顯示的，由另一份查核與第 3 階段處理。

## 執行的命令

```bash
review/env/setup.sh                                  # ed416eb 的版本，重建映像
review/phase2-fuzz/run.sh tests <輸出目錄>            # ed416eb，未修改，3 分 35 秒
review/fuzz-audit/run.sh                             # 本查核，約 3 分鐘；以 git archive 取出 ed416eb
```

輸出：`results-rerun-2026-12-23.txt`、`results-probe-2026-12-23.txt`。

本查核的腳本第一輪有四個錯誤（實驗改動擋掉合法訊息、兩個測試檔在同一行程執行、暫存目錄相撞、哨兵計數混入），修正後全部重跑。結果檔是修正後的版本。

## 限制與未執行

- 只有 x86_64、單機、Fast DDS。arm64、Apple Silicon、跨主機、其他 RMW：未執行。
- 沒有逐一審查通過的性質是否足夠嚴格，只確認它們重跑後仍通過。
