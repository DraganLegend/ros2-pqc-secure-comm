# 反駁：中度以上修正的測試、信任設定與 benchmark

日期：2026-12-23。反駁者不是修正的作者。對象分支 `claude/project-thread-rnoc36`，修正版 `80c433b`，修正前 `8a226d5`，說明在 `review/fix-plan/FIX-REPORT.md`、`PLAN.md`。
範圍（協調者指定）：(1) 改過的四個發現測試與 fuzz 參考模型；(2) 信任、金鑰、部署的修正與 SROS2；(3) benchmark 的修正。
**時鐘、sequence 與 executor 的正確性由另一個討論串負責，本報告不處理。**
產品程式碼與對方的分支都沒有修改。本報告與探針 push 到 `claude/project-thread-xh905u`。

## 結論

**三個範圍都無法推翻。** 沒有發現「修正只是放寬測試」或「SROS2 只是宣稱」的情形，也沒有發現必須改產品程式碼的新問題。
作者自己標示的限制（P1-06 只是部分、P1-28 只有警告、P1-01／P1-15 只有啟用 SROS2 才擋得住）都與我的觀察相符，沒有被誇大。

| 範圍 | 裁決 | 依據 |
|---|---|---|
| 1 改過的測試與 fuzz 模型 | 維持（改嚴，非放寬），PROVEN | 新測試在修正前 `8a226d5` 仍全部重現；突變檢查抓到全部 7 個「還原修復」的突變 |
| 2 信任、金鑰、部署、SROS2 | 維持，PROVEN（單機 UDP） | 規則測試 11、節點測試 2 全通過；SROS2 **實際執行**，8 項攻擊測試全過，且未啟用安全時的對照確實成立 |
| 3 benchmark P1-17 至 P1-21 | 維持，PROVEN | 改寫後的測試在修正前重現、修正後不重現；`.gitignore` 等靜態修正未過度排除已追蹤檔案 |

## 1. 改過的測試與 fuzz 參考模型：是改嚴，不是放寬

作者改寫了 P1-02、P1-18、P1-19、P1-20 的發現測試，以及 P1-17 相關的收尾，並把 fuzz 參考模型對齊新的接受條件。
反駁要回答的是：改寫後的測試能不能抓到原本的缺陷，還是被改鬆到連壞程式也會通過。

**(a) 把改寫後的測試跑在修正前的程式 `8a226d5` 上。** 若被改鬆，壞程式會通過。實際結果：全部仍重現。
（`output-2026-12-23/changed-tests-on-8a226d5.txt`）

| 測試 | 在 8a226d5 的結果 | 首次訊息 |
|---|---|---|
| P1-02 | REPRODUCED | signer 重啟後 10 筆只有 0 筆被執行，reason：Replayed or stale sequence |
| P1-17 | REPRODUCED | signer 配對前就發佈，遺失 69/80 筆 |
| P1-18 | REPRODUCED | 100/100 筆 e2e_ns 就是 age_ns，不含簽章前的時間 |
| P1-19 | REPRODUCED | 遺失 10 筆，最後一筆後 10 s 仍未結束 |
| P1-20 | REPRODUCED | CSV 的 OK 編號與實際通過的命令有 20 個不同 |

P1-02 的改寫特別檢查過：舊版測試只確認「測試節點看得到新 signer」，沒有確認 verifier 收得到，這正是我在上一個關卡指出的瑕疵。
改寫後加了 `verifier_hears_signer`，先等 verifier 對新 signer 的命令回覆 event 才計數。改寫後的測試在修正前仍穩定重現，代表修的是測試時序，不是把門檻改鬆。

**(b) 突變檢查：把每一項修復單獨還原，看測試或 fuzz 是否抓到。** 作者新增 7 個對準新規則的突變，全部被抓到，控制組正常。
（`output-2026-12-23/mutation-fix-regressions.txt`，mutation rc=0）

```
抓到 | 修復：不檢查未來時間戳     property=是 fuzz=sequence 節點property=是
抓到 | 修復：未來時間戳用 >=     property=是 fuzz=sequence
抓到 | 修復：不檢查就緒時刻     property=是
抓到 | 修復：就緒時刻用 <       property=是
抓到 | 修復：不偵測時鐘倒退     property=是
抓到 | 修復：不拒絕 NaN/Inf     property=是 fuzz=sequence,cdr 節點property=是
抓到 | 修復：預設視窗改回 64     節點property=是
```

連「邊界用錯比較符號」（`>` 寫成 `>=`、`<=` 寫成 `<`）都被抓到，代表 V8、V9 這些新性質測試是以文件的數值邊界（±100 ms、就緒時刻）獨立斷言，不是回頭對齊產品輸出。

**fuzz 全部工作通過（rc=0）**，兩個刻意保留的已知失敗仍恰好是 2 與 4 筆（`output-2026-12-23/fuzz.txt`）。參考模型的改動都是加條件（有限值、未來時間戳上限、就緒時刻），沒有放寬任何原有判定。
`spec.py` 對「就緒時刻不確定範圍內」的時間戳改為 `raise`，是把測試不該產生的輸入排除，不是放行。

## 2. 信任、金鑰、部署與 SROS2

**規則測試 `tests/fixes/test_rules.py` 11 項、`test_nodes.py` 2 項全通過（rc=0，`fixes-rules.txt`）。** 涵蓋：時鐘倒退後恢復、小幅對時容忍、signer 序號隨時鐘倒退仍遞增、`command_scope` 跨 namespace、trust store 失效即全部不信任且可恢復、重載不重置 replay、`clock_state_path`。以執行檔確認兩個節點啟動後都拒絕參數變更、第二個 verified 發佈者會記錄警告。

**SROS2 是實際執行的，不是「未執行」。** `tests/fixes/test_sros2.py` 在審查映像內用 `ros2 security` 建 keystore 與 enclave，啟用 `ROS_SECURITY_STRATEGY=Enforce` 後實跑完整命令路徑並發動攻擊。8 項全通過（rc=0，耗時約 2 分鐘，`fixes-sros2.txt`）：

- P1-01：沒有憑證的節點與只有 consumer 憑證的節點，發佈 `/cmd_vel/raw`（偽造 77）與 `/cmd_vel/verified`（偽造 88），啟用安全後都到不了下游，合法命令照常通過。每個情境都先在未啟用安全時確認攻擊成立。
- P1-15：未啟用安全時灌送 `/cmd_vel/signed` 確實造成合法命令遺失（對照成立）；啟用後灌送節點連不上該 topic，合法命令維持。
- P1-04：攻擊者呼叫 verifier 參數服務，啟用安全後得不到回應。

持有 consumer 憑證的攻擊者在每個情境都先訂閱 `/cmd_vel/verified` 確認自己已加入網路，排除「被擋下只是因為沒連上」。
因此在**單機、Fast DDS、UDP** 下，SROS2 對 P1-01、P1-15 的防護 PROVEN。跨主機、其他 DDS、arm64、實機：未執行。

**`.gitignore`（P1-14）沒有過度排除。** 修正版唯二被追蹤的金鑰相關檔（`src/keys/signer/README.md`、`src/keys/trust/trust_store.yaml`）在新規則下仍保持追蹤（README 靠 `!` 例外）。公鑰 `*_pub.key` 會被 `*.key` 忽略，但修正前的 `.gitignore` 也已忽略它；本專案的公鑰是在容器建置／執行時由 `pqc_generate_demo_keys` 產生，不提交，因此不是修正引入的新問題。

**誠實揭露的限制（維持，非缺陷）：** P1-06 兩台都在根 namespace 又共用金鑰時仍互相接受（`test_scope_mismatch` 與文件已載明）；P1-28 兩個 verifier 仍各自發佈一次，只多一則警告（`test_second_publisher` 確認警告會出現）。這些與 FIX-REPORT 一致。

## 3. benchmark P1-17 至 P1-21

改寫後的測試在修正前 `8a226d5` 全部重現（見 §1(a)），在修正版 `80c433b` 全部不再重現（`findings-on-fixed.txt`，隔離重跑見下）。重點檢查：

- **P1-18** 的 `latency_runner` 現在以 `perf_counter_ns` 量「發佈 raw 到收到 verified」，是真正的端到端時間，不再直接用 `age_ns`。測試同時斷言「不是每筆都等於 age_ns」，排除又退回舊行為。
- **P1-20** CSV 的 `sequence` 改為 runner 自己的命令編號，測試比對 CSV 的 OK 列與實際通過的命令；改寫用對稱差集，避免把啟動探針或遺失誤判為一致。
- **P1-19** 改以「量測中途暫停 signer 1 s 造成佇列溢位」製造遺失，與啟動時序（P1-17）脫鉤，所以通過不再依賴啟動遺失。
- **P1-21** 成功率分母改為送出筆數（`--count`），遺失計為失敗；並加上「CSV 列數大於 count 就報錯」的防呆。

## 我這次的限制與一個環境觀察

- 只在雲端 x86_64 單機容器、Fast DDS、UDP 執行。跨主機、arm64、實機：未執行。
- **findings 全套以 `--jobs 4` 併發重跑時，低度項（P1-33/34/35/38/39）會因 CPU 競爭出現 13 個 HARNESS ERROR（不可採信），不是修正造成。** 單一 job 隔離重跑後，P1-33 不再重現（修正以文件說明達成，符合 FIX-REPORT 的「順帶解決」），P1-34/35/38/39 仍穩定重現（低度項未修），0 個不可採信（`low-severity-isolated.txt`）。量測或驗收這些測試時不要與其他工作同時跑。
- 時鐘、sequence、executor 的正確性不在本報告範圍。就緒屏障（P1-07）與時間起點序號（P1-02）之間是否在穩定期誤拒合法命令，應由負責該範圍的討論串判斷。

## 實際執行的命令

修正版工作目錄 `$FIX`（`80c433b`），修正前 `$BEFORE`（`8a226d5`）。輸出在 `output-2026-12-23/`。

```bash
review/env/setup.sh
PRODUCT=$BEFORE tests/findings/run.sh --jobs 4 --repeat 1        # changed-tests-on-8a226d5.txt（改寫後測試在修正前仍重現）
tests/findings/run.sh --jobs 4 --repeat 2                        # findings-on-fixed.txt（35 不再重現）
tests/findings/run.sh --jobs 1 --repeat 2 -k 'p1_(33|34|35|38|39)'  # low-severity-isolated.txt（隔離，0 不可採信）
tests/fixes/run.sh -k 'not p1_'                                  # fixes-rules.txt（規則 11＋節點 2）
tests/fixes/run.sh -k 'p1_'                                      # fixes-sros2.txt（SROS2 8 項）
review/phase2-fuzz/run.sh tests                                  # fuzz.txt
review/phase2-fuzz/run.sh mutation                               # mutation.txt、mutation-fix-regressions.txt
```
（在修正版的工作目錄內執行，findings 與 fixes 以 `PRODUCT`／預設 repo 掛載切換待測產品。）
