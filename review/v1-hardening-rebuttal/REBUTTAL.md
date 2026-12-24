# 反駁：整理版的低度項修正與測試證據

日期：2026-12-24。反駁者不是修正的作者。對象分支 `claude/security-hardening-v1`，產品程式碼 `1ded93d`，HEAD `32c891f`（`1ded93d` 之後只有測試與文件改動，`src/` 相同，已用 `git diff --stat 1ded93d 32c891f -- src/` 確認為空）。
改動範圍 `9eae1b2..1ded93d` 的 `src/`（commit `17e626d`、`1ded93d`）。先前中度以上修正（`c965a7e`）的反駁見 `review/phase2-fix-rebuttal/`。
產品程式碼與對方分支都沒有修改。所有量測在雲端 x86_64 單機容器、Fast DDS、UDP 下執行，於 HEAD `32c891f` 的乾淨 checkout。

## 結論

**負責的範圍在 HEAD `32c891f` 都站得住，沒有必須改 `src/` 的問題。** 測試沒有被放寬；被點名的節點測試反而比原本更嚴格。43 個突變完整重跑全數被抓到，fuzz 在 HEAD 全綠。總覽內容與各測試表一致、整理過程沒有遺漏、分支沒有提交私鑰。
一個低風險殘留（時鐘超前錯誤日誌未清理 id）記在第 5 節，不需改 `src/`。

| 項目 | 裁決 | 依據 |
|---|---|---|
| 1. 時間戳正規化檢查 | 成立 | `stamp_is_valid` 要求 `sec>=0 且 nanosec<1e9`，每個瞬時只有一種表示；突變「不檢查 nanosec 範圍」「nanosec 用 <=」皆被抓到 |
| 1. 事件字串清理 | 成立 | `printable()` 套在 event 的 reason/source_id/key_id；突變「事件 reason 不清理」「事件名稱不清理」皆被抓到；唯一未清理的日誌在簽章驗證後才可達（§5） |
| 1. trust store 缺檔重試 | 成立 | 改用 `unloaded()`＋每秒 `reload_if_changed`；缺檔期間無可信金鑰、不簽章；findings P1-30 不再重現、控制組通過 |
| 1. 金鑰工具保留項＋原子替換 | 成立 | 獨立探針：保留他項、移除失效項、權限 0600/0644/0644、拒改無效 store；findings P1-37 不再重現 |
| 2. 節點測試是否放寬 | **收緊，非放寬** | 由發佈者數量改為 `pgrep`＋「`Private key loaded`==1」；舊式會因 DDS 探索延遲假通過（見 §2） |
| 3. 43 個突變完整重跑 | 43/43 抓到 | 四分片各一次完整跑，控制組 `正常`，含先前漏的 2 個 |
| 3. fuzz 在 HEAD 重跑 | 全綠 | 無失敗標記，已知失敗恰為 1（logic）＋4（live） |
| 4. 總覽正確、無遺漏、無私鑰 | 成立 | 測試表每列在 HEAD 重現一致；相對連結存在；分支無任何 `.key`／私鑰內容 |

輸出在 `output-2026-12-24/`。

## 1. 四項新改動

### 時間戳正規化（P1-32、P1-34）
`verifier_node.py` 新增 `stamp_is_valid(stamp)`：`sec >= 0 and nanosec < 1_000_000_000`。ROS 2 的 `Time` 在線上允許 `nanosec` 到 `2^32-1`，所以同一瞬時可用多種 `(sec, nanosec)` 表示；加上這個下界與上界後，`source_stamp_ns = sec*1e9 + nanosec` 對每個 `>=0` 的瞬時只有唯一表示，負時間回報 `SCHEMA_ERROR`。
突變檢查涵蓋：「不檢查 nanosec 範圍」「nanosec 用 <=」「不檢查未來時間戳」「未來時間戳用 >=」都被抓到。
作者誠實揭露的殘留（與觀察相符、屬 ROS 2 層）：字串尾端的 NUL 會被 ROS 2 截掉、無法解碼的封包在 ROS 2 層就被丟棄而沒有事件。

### 事件字串清理（P1-35）
`printable(text, limit)`：長度超限先截短（加 `…`），再把所有非可列印字元（控制字元、換行、雙向控制、其他空白分隔）換成 `\ufffd`。套在 `event.reason`、`event.source_id`、`event.key_id`（`verifier_node.py:346-348`）。
`reason` 即使由原始 `msg.source_id/key_id` 組成（如 Key-not-trusted 分支），也在寫入 event 前經 `printable`。突變「事件 reason 不清理」「事件名稱不清理」被抓到。findings P1-35 四個情境全部不再重現、控制組通過。殘留見 §5。

### trust store 缺檔重試（P1-30）
`TrustStore.from_file` 改為 `unloaded()`＋`reload_if_changed()`；缺檔時建立一個「不信任任何金鑰」的 store，`_housekeeping` 每秒重試，檔案出現後自動載入。verifier 缺檔期間所有命令得到 `KEY_NOT_TRUSTED`（都是拒絕）。signer 端 `_load_private_key` 每秒重試（`STEADY_TIME` 時鐘，不受 sim time 影響），載入成功前不簽章，並檢查私鑰長度 `== ML_DSA_44_PRIVATE_KEY_BYTES`。
行為改變（已於總覽第 4 節揭露、非放寬）：缺檔事件由 `INTERNAL_ERROR` 改為 `KEY_NOT_TRUSTED`，兩者都是拒絕。findings P1-30 不再重現、控制組通過。

### 金鑰工具保留項＋原子替換（P1-37）
`_replace_file` 以 `mkstemp(0600)`→`chmod(mode)`→`os.replace` 原子替換三個檔（私鑰 0600、公鑰 0644、store 0644），模式在 `replace` 前設好，讀者只會看到舊內容或新內容、不會看到過寬模式的中間檔。`_entries_to_keep` 保留其他信任項，移除「正在改寫的身分」與「指向被替換公鑰檔」的項目，且先呼叫 `TrustStore.from_file` 拒絕改寫無效的 store。
獨立探針（`output-2026-12-24/probe_keytool.py`，在 HEAD 的 src 上）確認：保留無關的 B、移除指向被替換檔的 C、權限 0600/0644/0644、store 可重載、改寫無效 store 會丟 `KeyStoreError`。findings P1-37 兩項不再重現、控制組通過。

## 2. 節點測試沒有被放寬（P1-31）

被點名的測試 `test_stopping_the_launch_does_not_respawn_the_signer` 在 `52f117d` 由
```
assert rig.until(lambda: not rig.n.count_publishers('/cmd_vel/signed') - 1, 10)
```
改為
```
rig.spin(2)
assert subprocess.run(['pgrep','-f','signer_node'], ...).stdout == ''
assert p.text().count('Private key loaded') == 1
```
舊式判斷「發佈者數量 == 1」。signer 被中斷後可能沒向 DDS 登出，topic 上的發佈者數要到租約逾時才更新，所以舊式可能在 signer 其實已停、或尚未真正停時，因探索資料延遲而**假通過**。新式直接看行程殘留（`pgrep`）並用日誌「`Private key loaded` 恰好一次」確認沒有重生——若 launch 在 SIGINT 後誤重生 signer，`pgrep` 會找到行程且日誌計數為 2，兩個斷言都會失敗。**這是收緊，不是放寬。** 總覽所稱「推測」只針對「為何舊式會飄」的 DDS 解釋；行為斷言本身可靠。HEAD 實跑 `PASSED`。

## 3. 完整重跑：突變與 fuzz（HEAD 32c891f）

- **突變（完整 43 個）**：`review/phase2-fuzz/run.sh mutation` 四分片各一次，全部 `exit=0`。合計 **43 個突變、43 個被抓到**，控制組「不改」為 `正常`，無存活。先前漏掉、由 `52f117d` 補測試（V15、V16）的兩個——「驗證：過期訊息也推進視窗」與「驗證：例外不攔截」——這次都 `抓到`。清單見 `output-2026-12-24/mutation-43-all-caught.txt`。
- **fuzz tests**：`review/phase2-fuzz/run.sh tests` 無 `以上工作失敗`／`已知失敗的數量改變`；`known_failures_logic`＝`1 failed`、`known_failures_live`＝`4 failed`（皆為預期的規格未定義或 ROS 2 行為）；`props_verifier` 15 passed＋1 xfailed（含 V15／V16）。
- `6d4b65d` 把 V16 中「例外傳出 callback」由測試錯誤改成 `AssertionError`，使該突變能被正確判為失敗，而不是中斷測試——是測試架的正確性修正。

## 4. 其他在 HEAD 的量測（佐證，與總覽一致）

| 命令 | 結果 |
|---|---|
| `review/env/run_checks.sh` | 單元測試 54 passed；模擬 benchmark plain 與 app_sig 皆 100/100、無遺失 |
| `tests/findings/run.sh --jobs 3` | 58 個發現測試，4 個仍重現（恰為 P1-01、P1-15、P1-24、P1-28），對照 38，**不可採信 0** |
| `tests/fixes/run.sh` | 規則 26、節點 6（含改過的 P1-31）、SROS2 8 全通過 |

仍重現的 4 項都在預期內：P1-01／P1-15 需啟用 SROS2、P1-24（`sign_ns` 預設 0，非安全問題）、P1-28（只有日誌錯誤）。本輪 `--jobs 3` 下低度項沒有出現 CPU 競爭造成的「不可採信」。

## 5. 低風險殘留（不需改 src/，記錄供 Mike／作者參考）

事件欄位都經 `printable()` 清理，但 `_check_freshness` 的時鐘超前錯誤日誌（`verifier_node.py:264`）仍以原始 `msg.source_id/msg.key_id` 內插進 logger。該路徑只有在**簽章驗證成功之後**才可達，此時 `(source_id, key_id)` 已綁定在可信簽章上（digest 涵蓋這兩個欄位），外部未授權者無法藉此注入控制字元；能影響的只有本來就被授權供裝的簽章者的 id 命名。屬低風險殘留，與事件清理的目的（防未授權輸入）不衝突，**不構成必須改 src/ 的問題**。其餘 logger 只內插設定檔路徑或例外字串，不含攻擊者可控的 msg 欄位。

## 6. 限制

只在雲端 x86_64 單機、Fast DDS、UDP 執行；arm64、跨主機、實機、其他 DDS：未執行。時鐘、重放視窗與 signer 重啟的正確性由 TTL 討論串負責，不在本報告範圍。

## 實際執行的命令

HEAD worktree＝`32c891f`。先 `review/env/setup.sh` 一次。

```bash
git diff --stat 1ded93d 32c891f -- src/            # 空：src 相同
review/phase2-fuzz/run.sh mutation <out>/mutation  # 43/43 抓到
review/phase2-fuzz/run.sh tests    <out>/fuzz      # 全綠，已知失敗 1+4
tests/fixes/run.sh                                 # 規則26 / 節點6 / SROS2 8
tests/findings/run.sh --jobs 3                     # 4 重現(01/15/24/28)、0 不可採信
review/env/run_checks.sh                           # 單元54 / benchmark 100,100
# P1-37 獨立探針（review 映像，HEAD 的 src）
python3 output-2026-12-24/probe_keytool.py         # PROBE PASS
```
