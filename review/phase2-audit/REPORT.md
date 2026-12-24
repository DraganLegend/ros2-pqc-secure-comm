# 第 2 階段失敗測試的獨立查核

日期：2026-12-23。查核對象：分支 `claude/project-thread-jkdtch`，commit `85e9c66`，`tests/findings/`。
查核者不是這批測試的作者。產品程式碼與對方的測試都沒有修改；所有修補只存在於容器內的副本。

## 結論

1. **58 個測試的失敗都來自所列的產品行為，沒有一個是環境或測試架造成的假失敗。**（PROVEN，範圍見「限制」）
2. **但只有 21 個能算漏洞或產品缺陷。** 其餘 37 個是設計或部署邊界，或期望由測試作者自行選定，不能直接當成漏洞數量。
3. **會影響第 3 階段量測、必須先停下的錯誤：沒有。** 現有 benchmark 的數字不能沿用，第 3 階段必須避開下方「量測前必須做到」所列的問題。
4. 有 4 個編號的測試本身有瑕疵（P1-02、P1-18、P1-19、P1-20）。產品缺陷仍在，但在拿它們驗收修正之前應先修測試。

| 分類 | 測試數 | 編號數 |
|---|---|---|
| 1 漏洞或產品缺陷 | 21 | 16 |
| 2 設計或部署邊界，或期望由作者選定 | 37 | 23 |
| 3 環境造成 | 0 | 0 |
| 4 測試或測試架錯誤造成失敗 | 0 | 0 |

P1-09 的兩個測試分屬 1 與 2，所以編號數相加是 39，實際是 38。

**分類判準（查核者的判斷，可以爭議）：** 違反文件明載的保護目標或欄位定義、回報內容與事實不符、或正常操作下功能失效，列為 1。
規格沒有定義，或文件已列為非目標或已揭露的限制，列為 2。列為 2 不代表不值得修，例如 P1-16、P1-22、P1-25、P1-31 都有安全影響。
58 列的測試名稱、斷言、實際訊息、原因、產品行號與依據在 **[TABLE.md](TABLE.md)**。

## 怎麼確認不是假失敗

| 檢查 | 結果 |
|---|---|
| 對方原入口跑 1 次 | 57/58 失敗，P1-18 該次通過；對照 38/38 通過；既有測試 4 passed |
| 自寫外掛記錄失敗位置，跑 2 次 | 58 個都 2/2 失敗。每次都是 `AssertionError`，落在測試函式本體的同一個目標 `assert`；沒有前置條件失敗。對照 38 個都 2/2 通過 |
| 每次只套一組自寫最小修補，共 34 組 | 33 組使目標測試轉為通過，對照沒有失敗。例外是 P1-20，見瑕疵 ④ |
| 改用預設共享記憶體傳輸，端到端與 benchmark 測試 | 23 個發現測試中 22 個在同一斷言失敗，18 個對照通過。P1-07 是前置條件不成立（`HarnessError`），無法判定；與 P1-29 記錄的「強制終止後重連很慢」相符，根因 NOT PROVEN |

沒有自寫修補的是 P1-01、P1-15、P1-16、P1-24。前三者的失敗訊息直接顯示原因，且對照通過；P1-24 是固定填 0。

## 「暫時修補後 56 個轉為通過」是否可信

**大致成立，但不穩定，而且不能解讀成 56 個修正都有效。**

- 套用作者的修補重跑：第 1 次 55/58 通過，多失敗一個 P1-02。第 2 次（每項 2 回）56/58 通過，但 P1-02 的對照失敗 1/2，作者的入口因此判定整輪不可採信。
- P1-01 與 P1-15 仍失敗，與作者的說明相符。
- P1-24 的修補把 `sign_ns` 填成假值 1，只證明測試讀這個欄位。作者已自行揭露。
- 只等配對（只修 P1-17）就會讓 P1-19 與 P1-20 也通過，即使「不會結束」與「編號錯位」兩個缺陷都還在。所以這兩項在作者修補下通過，不能證明缺陷已修好。P1-19 另以單獨的期限修補證實。
- 部分測試是因為修補選了「拒絕」而通過，例如拒絕改參數、拒絕啟動第二個 verifier。這符合作者寫明的可接受行為。

## 測試本身的瑕疵

**① P1-02 與它的對照：沒有等 verifier 連上新的 signer。**
測試只確認「旁聽節點看得到新 signer 的訊息」，沒有確認 verifier 也收得到。未修改的產品上，單獨重跑對照 30 次，失敗 3 次：10 筆命令都已簽出，但 verifier 沒有任何回應。
作者修補版上，發現測試 59 次中失敗 5 次；有記錄細節的 1 次是同一原因。
原本的失敗仍是真的：未修改的產品重跑 15 次，15 次都失敗、最後的回應都是 REPLAY，而且 10 筆命令每一筆都有收到回應。

**② P1-18：結果取決於停頓落點。**
重跑 30 次，1 次通過。該次 signer 剛送出第 11 號訊息就被暫停，旁聽節點收到了，verifier 要等 signer 恢復才收到，於是 `age_ns` 本身含有 409.9 ms，斷言 `>= 300` 因錯誤的原因成立。
缺陷仍在：失敗的執行中 `e2e_ns` 全部等於 `age_ns`。建議改為直接檢查這一點。對照表寫的 8/8 應改為「偶爾會通過」。

**③ P1-19、P1-20：沒有與 P1-17 隔離。** 兩者靠啟動遺失製造條件，見上一節。

**④ P1-20：斷言比缺陷嚴格，且測試架的就緒探針會混進 CSV。**
我的修補改以實際命令編號記錄後，8 次中仍有 7 次失敗，原因是探針多出一列，或 runner 漏掉開頭。但結果為 OK 的列中，編號錯誤的有 0 列。
未修改的產品跑 5 次，編號對不到實際通過命令的列數是 11/11、49/49、12/12、27/49、28/52。因此編號錯位是 PROVEN，但「斷言失敗」本身不足以證明它。

作者首輪不穩定的兩個對照（P1-20 4/5、P1-24 2/5）同樣來自啟動遺失。修正後的版本，我這邊在兩種傳輸下共 4 次都通過。

## 對第 3 階段量測的影響

**必須先停下的錯誤：沒有。** 依據是未修改的產品，在確認整條路徑就緒後的檢查：

| 檢查（單機容器，100 Hz） | UDP | 預設傳輸 |
|---|---|---|
| 3 回合，每回合 1,000 筆：簽出、event、verified 各 1,000 筆，順序一致 | 3/3 | 3/3 |
| 每筆 event 都對得回原命令，沒有非 OK 結果 | 3/3 | 3/3 |
| 另一行程的 `perf_counter_ns` 落在本行程前後讀值之外 | 0/1,500 | 0/1,500 |
| `REALTIME − MONOTONIC` 相對回合起點的變動 | 5 µs 以內 | 7 µs 以內 |

前一輪（每種傳輸 4 回合，每回合 1,500 筆）的簽出與 verified 都完整。UDP 有 3 回合少 1 筆 event，原因是我的收尾條件沒有等 event：verifier 先發 `verified`，才發 event。修正後已不再出現。這不是漏接，但第 3 階段收尾時也要注意。

### 已知的 benchmark 缺陷：必須取代，不必停下

| 問題 | 不處理的後果 |
|---|---|
| P1-18 `latency_runner.py:112` | 現有 e2e 只是 age，不含編碼前的排隊與傳輸，**長尾會被低估或漏掉** |
| P1-17、P1-19、P1-20 | 樣本缺開頭、不結束、送出時間對到錯的命令 |
| P1-21 | 遺失的命令不計入成功率 |
| P1-24 | 沒有簽章時間 |

### 量測前必須做到

1. **以完整路徑確認就緒。** 送 raw、收到 verified，連續成功才開始。只看配對數或「看得到 signed」都不夠（瑕疵 ①）。
2. **自己編號，不用 signer 的 `sequence` 推算。** 收尾時等 event 到齊，並報告送出、簽出、驗證、收到各幾筆。
3. **分段時間用 `perf_counter_ns`（單調時鐘），不用 `age_ns`。** `age_ns` 用可調整的系統時鐘，且負值會變成 0（P1-03）。跨主機時單調時鐘不能相減。
4. **`verify_ns` 不是純驗章時間。** 它包含發佈 `verified`，但不含 rclpy 解碼訊息的時間（`verifier_node.py:87,147,152`）。分段時要另外計時。
5. **每回合用新的 domain 或容器，並確認舊節點已結束。** N-01 的殘留節點會成為第二個 verifier，使命令重複執行（P1-28）。不要只靠 SIGTERM。
6. **UDP 與預設共享記憶體分開報告。** 預設傳輸不要用 `kill -9` 後立刻重啟。
7. **暖機樣本另外列，不要直接刪除。** signer 與 verifier 的佇列深度只有 10，CPU 競爭時要同時報告遺失數，否則長尾會因丟棄而變好看。
8. 固定 `liboqs-python` 版本，否則不同日期重建的映像不可比較。

## 限制

- 只在 x86_64 雲端單機容器執行。arm64、Apple Silicon、跨主機、實機：**未執行**。
- 有效性檢查每回合最多 1,500 筆、固定 100 Hz。10,000 筆、其他速率、CPU 競爭下是否遺失：**未執行**。
- 本次沒有量測延遲，也沒有產生可引用的延遲數字。
- 對方入口那次 P1-18 通過，沒有留下細節；它與重跑中的那一次同因，屬推論（NOT PROVEN）。
- verifier 為何偶爾晚約 2 秒才連上新 signer：NOT PROVEN。
- 有效性檢查另有一輪（每種傳輸 4 回合）執行後沒有保存輸出，不列入依據。

## 實際執行的命令

`TARGET` 是 `85e9c66` 的 checkout，`PATCHED` 是套用作者暫時修補的副本。輸出在 [output-2026-12-23](output-2026-12-23)。

```bash
review/env/setup.sh
EXISTING_TESTS=1 $TARGET/tests/findings/run.sh --repeat 1              # author-entry.txt，離開碼 1（仍可重現）
review/phase2-audit/run.sh $TARGET  $OUT baseline 2                    # baseline.txt、baseline.json
review/phase2-audit/run.sh $TARGET  $OUT causal                        # causal.txt
review/phase2-audit/run.sh $TARGET  $OUT repeat 30 none test_p1_18     # p1-18-x30.txt
review/phase2-audit/run.sh $TARGET  $OUT repeat 8 20_map_command test_p1_20   # p1-20-fixed-x8.txt
review/phase2-audit/run.sh $TARGET  $OUT repeat 5 none test_p1_20      # p1-20-x5.txt
review/phase2-audit/run.sh $TARGET  $OUT repeat 15 none test_p1_02     # p1-02-x15.txt
review/phase2-audit/run.sh $TARGET  $OUT repeat 30 none test_control_p1_02    # p1-02-control-x30.txt
review/phase2-audit/run.sh $PATCHED $OUT repeat 20 none _p1_02         # p1-02-author-patch-x20.txt（另有 12、12、15 次，只保留計數）
PRODUCT=$PATCHED $TARGET/tests/findings/run.sh --repeat 1              # author-patch-run1.txt，離開碼 1
PRODUCT=$PATCHED $TARGET/tests/findings/run.sh --repeat 2              # author-patch-run2-x2.txt，離開碼 2
TRANSPORT=default review/phase2-audit/run.sh $TARGET $OUT repeat 1 none 'test_(e2e|bench)'    # default-transport.txt
review/phase2-audit/run.sh $TARGET  $OUT validity 4 1500 100           # validity-first.txt（收尾條件修正前）
review/phase2-audit/run.sh $TARGET  $OUT validity 3 1000 100           # validity.txt
python3 review/phase2-audit/report.py output-2026-12-23/baseline.json  # TABLE.md
```
