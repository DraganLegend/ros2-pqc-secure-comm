# 反駁：中度以上修正的測試、信任設定與 benchmark

日期：2026-12-23。反駁者不是修正的作者。對象分支 `claude/project-thread-rnoc36`。
修正版本在反駁過程中前進了三次：`80c433b`（第一版）→ `c965a7e`（補時鐘缺口）→ `0362457`（HEAD，更新 fuzz 模型、補 V11/V12 與突變）。
修正前（A/B 的基準）`8a226d5`。`c965a7e` 與 `0362457` 的 `src/` 相同，差別只在測試、fuzz 模型與文件。
範圍（協調者指定）：(1) 改過的四個發現測試與 fuzz 參考模型；(2) 信任、金鑰、部署與 SROS2；(3) benchmark。
**時鐘、sequence 與 executor 的正確性由另一個討論串負責，本報告只在它們影響上述三項時才觸及。**
產品程式碼與對方分支都沒有修改。報告與探針 push 到 `claude/project-thread-xh905u`。

## 結論

**三個範圍在最終版 `0362457` 都無法推翻。** 過程中在 `c965a7e` 找到一個真問題（fuzz 參考模型沒跟著更新，整套 fuzz 轉紅），已先行回報，作者在 `78fd1bf` 修好，我在 `0362457` 獨立複驗為綠。
沒有發現必須改產品程式碼的新問題；作者標示的限制都與觀察相符，沒有誇大。

| 範圍 | 裁決 | 驗證 commit | 依據 |
|---|---|---|---|
| 1a 改過的四個發現測試 | 維持（改嚴非放寬） | 8a226d5（重現）、0362457（通過） | 改寫後測試在修正前仍全部重現；修正後不再重現 |
| 1b 新增的 8 個規則測試 | 有意義、非贅餘 | 80c433b（4 個失敗）、c965a7e（全過） | 對準時鐘缺口，4 個在補洞前的 80c433b 會失敗 |
| 1c fuzz 參考模型 | **c965a7e 有缺、0362457 修好** | c965a7e（紅）、0362457（綠） | 見 §4。模型更新獨立於產品行為，突變檢查佐證 |
| 2 信任、金鑰、部署、SROS2 | 維持（單機 UDP） | c965a7e＝0362457（src 相同） | 規則 18、節點 2 全過；SROS2 實跑 8 項全過、對照成立 |
| 3 benchmark P1-17 至 P1-21 | 維持 | 8a226d5（重現）、c965a7e（不重現） | 改寫測試在修正前重現、修正後不重現 |

每項輸出在 `output-2026-12-23/`，檔名以 commit 前綴標示。

## 1a. 改過的四個發現測試：改嚴，不是放寬

作者改寫了 P1-02、P1-18、P1-19、P1-20 的發現測試與 P1-17 的收尾。`tests/findings` 從 `80c433b` 到 `0362457` 都相同。
把改寫後的測試跑在修正前 `8a226d5` 上，全部仍重現（`changed-tests-on-8a226d5.txt`）：

| 測試 | 8a226d5 | 首次訊息 |
|---|---|---|
| P1-02 | REPRODUCED | signer 重啟後 10 筆只有 0 筆被執行，reason：Replayed or stale sequence |
| P1-17 | REPRODUCED | signer 配對前就發佈，遺失 69/80 筆 |
| P1-18 | REPRODUCED | 100/100 筆 e2e_ns 就是 age_ns，不含簽章前的時間 |
| P1-19 | REPRODUCED | 遺失 10 筆，最後一筆後 10 s 仍未結束 |
| P1-20 | REPRODUCED | CSV 的 OK 編號與實際通過的命令有 20 個不同 |

P1-02 的改寫加了 `verifier_hears_signer`，先等 verifier 對新 signer 的命令回覆 event 才計數，修的是上一關卡指出的測試時序，不是改鬆門檻。

在 `0362457` 獨立重跑全套 findings（`c965a7e-findings.txt`，src 與 0362457 相同）：**35 個不再重現、23 個仍重現、0 個不可採信。** 與作者一致。
（低度項 P1-33/34/35/38/39 在 `--jobs 4` 併發且機器吃緊時會因 CPU 競爭出現「不可採信」；單一 job 隔離重跑就 0 個，見 `low-severity-isolated.txt`。本輪未發生。）

## 1b. 新增的 8 個規則測試有意義

`c965a7e` 在 `tests/fixes/test_rules.py` 新增 8 個時鐘相關測試（反駁 1–5、P1-03、P1-16）。把這些測試跑在補洞前的 `80c433b` 產品上，7 個中有 4 個失敗
（`new-rules-on-80c433b.txt`：`fast_signer_is_not_revived_by_clock_step`、`future_command_cannot_be_replayed_without_newer_traffic`、`signer_restart_after_excursion_needs_a_new_key_id`、`clock_state_covers_a_signer_that_runs_ahead`）。
代表它們確實抓得到 `c965a7e` 所補的缺口，不是贅餘。這些缺口的正確性本身歸時鐘討論串。

## 2. 信任、金鑰、部署與 SROS2（在 c965a7e，src 與 0362457 相同）

- **規則測試 `test_rules.py` 18、`test_nodes.py` 2 全通過**（`c965a7e-fixes-rules.txt`）：時鐘倒退恢復、小幅對時容忍、signer 序號隨時鐘倒退仍遞增、`command_scope` 跨 namespace、trust store 失效即全部不信任且可恢復、重載不重置 replay、`clock_state_path`；以執行檔確認參數不可變更、第二個 verified 發佈者會警告。
- **SROS2 實際執行，8 項攻擊測試全過**（`c965a7e-fixes-sros2.txt`，約 2 分鐘）。沒有憑證與只有 consumer 憑證的攻擊者，發佈 raw／verified、灌送 signed、呼叫參數服務，啟用 `Enforce` 後都到不了下游；每個情境都先確認未啟用安全時攻擊成立，持憑證者先確認已加入網路。單機、Fast DDS、UDP 下 P1-01、P1-15 的防護 PROVEN；跨主機、其他 DDS、arm64、實機：未執行。
- **`.gitignore`（P1-14）沒有過度排除**：唯二被追蹤的金鑰相關檔仍保持追蹤；公鑰 `*_pub.key` 本來在修正前就已被忽略（執行時產生、不提交）。
- **誠實揭露的限制（維持，非缺陷）**：P1-06 兩台都在根 namespace 又共用金鑰時仍互相接受；P1-28 兩個 verifier 仍各自發佈一次、只多一則警告（`test_second_publisher` 確認）。與 FIX-REPORT 一致。

## 3. benchmark P1-17 至 P1-21

改寫後的測試在 `8a226d5` 全部重現（§1a）、在修正版不再重現（§1a 的 35 個含這幾項）。重點：

- **P1-18** `latency_runner` 改以 `perf_counter_ns` 量「發佈 raw 到收到 verified」，是真正的端到端時間，不再直接用 `age_ns`；測試另斷言「不是每筆都等於 age_ns」，防止退回舊行為。
- **P1-20** CSV 的 `sequence` 改為 runner 自己的命令編號，測試以對稱差集比對 CSV 的 OK 列與實際通過的命令。
- **P1-19** 改以「量測中途暫停 signer 1 s 造成佇列溢位」製造遺失，與啟動時序脫鉤。
- **P1-21** 成功率分母改為送出筆數，遺失計為失敗，並加「CSV 列數大於 count 就報錯」防呆。

## 4. fuzz 參考模型：c965a7e 的真問題，0362457 已修好

**在 `80c433b`，`review/phase2-fuzz/run.sh tests` 通過（我第一輪驗過）。在 `c965a7e` 它失敗**（`c965a7e-fuzz-FAILED.txt`）：
props_verifier、live_props、fuzz_sequence 都報「參考模型說 OK，產品回 REPLAY」，例如 `model=['OK'] product=REPLAY seq=9223372036854775803`。

原因（已重現，PROVEN）：`c965a7e` 的時鐘缺口修正在「未來時間戳」分支新增一行，把被判 `EXPIRED` 的命令的 sequence 也消耗進 replay 視窗（`verifier_node.py`），
但 `c965a7e` 沒有同步更新 fuzz 參考模型 `spec.py`，造成模型與產品不一致，fuzz 整套轉紅。這版的 `tests/fixes` 新規則測試有涵蓋新行為，fuzz 模型卻漏了。
（作者事後說明：`c965a7e` 給出時，對應的模型更新還在未 commit 的工作目錄。）

**我用探針直接重現了底層行為**（`probe-window-poison.py`，在 `c965a7e`／`0362457` 的 src 上）：一筆合法簽章、時間戳在未來 10 分鐘的命令被判 `EXPIRED`，
但它的 sequence（等於未來時間，非常大）被記進視窗；接著一筆正常命令（sequence 較小）被判 `REPLAY`。verifier 等於被卡住，要重啟或換 `key_id` 才恢復。
作者在錯誤訊息與 FIX-REPORT §5 已把 signer 時鐘超前列為「刻意維持的代價」。「單一未來時間戳命令就能卡住後續合法命令」是否可接受，屬 sequence／replay，已交時鐘討論串判斷。

**作者在 `78fd1bf` 更新模型，`3d0c887` 補 V11、V12 與兩個突變。我在 HEAD `0362457` 獨立複驗：**

- **`review/phase2-fuzz/run.sh tests` 全綠**（`0362457-fuzz.txt`，rc=0，無失敗清單，已知失敗仍恰為 2＋4）。
- **模型更新是獨立描述規則，不是照抄產品**：`spec.py` 只有「領先超過 100 ms」分支用掉序號，「過舊」與「早於就緒時刻」不碰視窗。這個不對稱是刻意的規則選擇，也由節點層的 `test_rules` 獨立驗證。V11、V12 用硬編碼的期望（未來被拒命令時間到了仍不接受、但嚴格更大的序號仍可用；倒退前簽的命令之後任何時間都不接受），不經參考模型。
- **`ops.py` 的蛻變性質放寬範圍最小**：「移除被拒訊息重跑」現在只保留 `EXPIRED 且 stamp > now+SKEW` 的訊息（正好是會用掉序號的集合），其餘被拒訊息照樣移除，且斷言由「仍為 OK」收緊為「result_code 相同」。該條件與其他 EXPIRED 原因互斥，沒有過度放寬。
- **突變檢查抓到全部 9 個「還原修復」突變**（`0362457-mutation.txt`，含新增的「未來命令不用掉序號」「倒退門檻漏算 signer 領先量」），連邊界比較符號用錯都抓到，樣式仍對得上改動後的 verifier。

## 我的限制與一個環境觀察

- 只在雲端 x86_64 單機容器、Fast DDS、UDP 執行。跨主機、arm64、實機：未執行。
- findings 全套以 `--jobs 4` 併發且機器吃緊時，低度項會因 CPU 競爭出現「不可採信」，不是修正造成；單一 job 隔離重跑 0 個。量測或驗收這些測試時不要與其他工作同時跑。
- 時鐘、sequence、executor 的正確性不在本報告範圍；§4 的視窗污染疑慮已轉時鐘討論串。

## 實際執行的命令

修正前 `8a226d5`，三個修正版工作目錄分別為 `80c433b`、`c965a7e`、`0362457`。輸出在 `output-2026-12-23/`，檔名前綴標示 commit。

```bash
review/env/setup.sh
# 1a 改寫測試沒放寬
PRODUCT=<8a226d5> tests/findings/run.sh --jobs 4 --repeat 1      # changed-tests-on-8a226d5.txt
tests/findings/run.sh --jobs 4 --repeat 2                        # c965a7e-findings.txt（35/23/0）
# 1b 新規則測試有意義（把 0362457 的 test_rules.py 跑在 80c433b 產品上）
tests/fixes/run.sh -k '<8 個新測試>'                             # new-rules-on-80c433b.txt（4 失敗）
# 2 信任 / SROS2（c965a7e）
tests/fixes/run.sh -k 'not p1_'                                 # c965a7e-fixes-rules.txt（18＋2）
tests/fixes/run.sh -k 'p1_'                                     # c965a7e-fixes-sros2.txt（8）
# 4 fuzz：c965a7e 紅、0362457 綠
review/phase2-fuzz/run.sh tests        # c965a7e：c965a7e-fuzz-FAILED.txt；0362457：0362457-fuzz.txt
review/phase2-fuzz/run.sh mutation     # c965a7e-mutation.txt（7）；0362457-mutation.txt（9）
python3 probe-window-poison.py                                  # 未來時間戳污染視窗（c965a7e/0362457 的 src）
```
