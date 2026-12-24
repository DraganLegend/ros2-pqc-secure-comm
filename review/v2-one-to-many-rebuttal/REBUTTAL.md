# 反駁：一對多（多機器人）功能

日期：2026-12-24。反駁者不是修正的作者。對象分支 `claude/security-hardening-v1`，一對多的 `src/` 改動在 `91b753e`（範圍 `1ded93d..91b753e`），HEAD `388cb3d`（`src/` 與 `91b753e` 相同，已用 `git diff --stat 91b753e 388cb3d -- src/` 確認為空）。
`src/` 改動只有 `verifier_node.py` 與 `config/verifier.yaml`、`config/signer.yaml`。產品程式碼與對方分支都沒有修改。量測在雲端 x86_64 單機容器、Fast DDS、UDP、HEAD `388cb3d` 執行。
**時鐘狀態檔（`91b753e` 同時改到的 `clock_state_path` 預設 `auto`、背景寫入）由 TTL 討論串負責，不在本報告範圍。**

## 結論

**一對多功能在 HEAD `388cb3d` 站得住，我負責的範圍沒有必須改 `src/` 的問題。** 跨群組／跨 scope 的命令由簽章擋下（非僅靠 topic 路由）；重複偵測不會誤報、仍抓得到真重複；有無 namespace 的輸出 topic 命名正確；SROS2 的每台 policy 有文件且實測可擋。新測試可靠（連跑穩定），作者「第一次失敗是 DDS 晚配對、加等待後通過」的推測成立。原本 43 個突變不含新功能，我補了兩個新功能突變，都被新測試抓到。

| 範圍 | 裁決 | 依據 |
|---|---|---|
| robot_id／command_scope 的輸出 topic | 正確 | `test_output_topic` 四組參數全過；輸出為 `/<robot_id>/cmd_vel/verified`，robot_id 空時退回 namespace |
| 有 namespace 時 topic 改名 | 正確 | `scoped_topic_name` 根 scope 不改名；ns=`/robot1` 或 robot_id=`robot1` 都得 `/robot1/cmd_vel/verified` |
| 重複偵測誤報／漏報 | 無誤報、不漏真重複 | 兩台不同 robot_id 無警告；相同 robot_id→「2 publishers on /robot1/cmd_vel/verified」且命令執行兩次（只報錯） |
| 同群組重放 | 擋下 | 每台 verifier 各自的 replay window：同群組兩台首次 OK、再餵 REPLAY |
| 跨群組／跨 scope 重放 | 由簽章擋下 | command_scope 進入 signed `topic_name`→digest；不同 scope／topic 的命令 SIG 不符，即使共用金鑰也拒 |
| SROS2 權限涵蓋新 topic | 成立（每台模板＋文件） | 出廠 policy 是單機模板；docs/sros2 指示每台複製 enclave 並改名；`test_robot_enclave_can_only_publish_its_own_output` 實測 robot1 憑證不能輸出 robot2 |
| 新測試是否可靠 | 可靠 | 一對多節點測試連跑 3 次全過；「DDS 晚配對」推測成立（§4） |
| 新功能的突變覆蓋 | 已補、有偵測力 | robot_id 被忽略（verified／event 兩處）皆使一對多測試失敗（§5） |

輸出在 `output-2026-12-24/`。

## 1. 設計與安全邊界

一個 signer 為一個群組（`command_scope`）簽命令；群組內多台 verifier（各自 `robot_id`）都訂閱同一個 scoped 輸入 topic，但各自發佈到 `/<robot_id>/cmd_vel/verified` 與 `/<robot_id>/pqc/verify_event`。這樣群組命令會被每台執行，但各走自己的輸出，下游（各機器人的馬達端）只收自己的。
- `command_scope` 進入 **簽章涵蓋的** `topic_name`（`scoped_topic_name(scope, '/cmd_vel/raw')` → `/<scope>/cmd_vel/raw`，再經 `TwistAdapter.build_canonical_bytes` 的 `_pack_string(topic_name)` 納入 digest）。所以群組歸屬是被簽章綁定的，不是只靠 topic 路由。
- `robot_id` **不進簽章**，只決定本機輸出 topic；它是啟動參數、執行中不可改（參數變更一律拒絕）。

這些與作者在 `docs/threat_model_zh.md` 的揭露一致（第 97、101、111、142 行）：robot_id 不含在簽章內、只該由一台執行的命令不可用群組 scope 簽、同 robot_id 會重複執行且只報錯、同 domain 無 robot_id 會共用輸出。都是正確且誠實的設計邊界。

## 2. 輸出 topic 與 namespace（HEAD 實測）

`test_output_topic` 四組參數全過：

| namespace | 參數 | 輸出 topic |
|---|---|---|
| （無） | robot_id 空 | `/cmd_vel/verified` |
| （無） | robot_id=robot1 | `/robot1/cmd_vel/verified` |
| /robot1 | robot_id 空（取 namespace） | `/robot1/cmd_vel/verified` |
| /fleet | robot_id=robot1 | `/robot1/cmd_vel/verified` |

`scoped_topic_name` 對根 scope 不改名（維持無 namespace 部署的行為）。robot_id 空時退回 node namespace，與輸入 scope 的預設一致。

## 3. 重複偵測、同群組與跨群組（HEAD 實測）

- **節點測試 `test_group_reaches_each_robot_once_and_only_duplicates_are_reported`**：兩台 verifier（command_scope=fleet，robot_id=robot1/robot2）＋一個 fleet signer，10 筆命令每台各收到一次、各在自己的 topic、共用 `/cmd_vel/verified` 收到 0 筆、無 `publishers on` 警告。接著多開一台 robot_id=robot1 的 verifier → 出現「2 publishers on /robot1/cmd_vel/verified」且 robot1 每筆執行兩次（20 筆）、robot2 仍 10 筆、robot2 無警告。即**誤報為零、真重複抓得到、且只報錯不停止**。
- **規則測試**：`test_group_command_runs_once_on_every_robot`（兩台首次 OK、再餵 REPLAY，各自 replay window）；`test_command_for_others_is_refused_despite_a_shared_key` 三組參數全過——(a) 不同 command_scope（fleet_a vs fleet_b）、(b) 不同 topic_name（/robot1 vs /robot2 的 raw）、(c) 單機 scope `robot1` vs 群組 scope＋robot_id=robot1——即使共用金鑰也因 signed topic_name 不符而拒。**跨群組／跨 scope 重放被簽章擋下。**

## 4. 「DDS 晚配對」推測（§查證）

作者在 `ebcd406` 為一對多節點測試加入等待（`duplicated()` 迴圈，最多 20 s），說明是「signer 可能較晚才發現新的 verifier」。
查證：這個等待是**就緒閘**——先送負值探針、直到 robot1 真的看到某值出現兩次（代表新多開的 verifier 已開始發佈）才跑真正的 `send(100)` 斷言；若新 verifier 一直沒上線，`need(...,20)` 會失敗。因此它是等「重複 verifier 真的運作」後才驗，不是放寬門檻。
我在乾淨 HEAD 連跑該測試 3 次全部通過、約 9 s（`output-2026-12-24/one-to-many-node-test-3runs.txt`）。推測成立，測試可靠。

## 5. 補上新功能的突變檢查

原本 43 個突變不含一對多路由。我對 HEAD 的 src 套兩個新功能突變，各自重建後跑一對多節點測試：

| 突變 | 結果 |
|---|---|
| verified topic 忽略 robot_id（固定 `/cmd_vel/verified`） | 測試失敗：`兩台機器人沒有都收到命令`（暖機階段就擋下） |
| event topic 忽略 robot_id（固定 `/pqc/verify_event`） | 測試失敗：`assert all(events.values()) and not rig.verified` False |

兩者都被現有的一對多節點測試抓到，證明該測試對路由回歸有偵測力。輸出見 `output-2026-12-24/mutation-*.txt`。

## 6. SROS2

出廠 `security/policy.xml` 是單機模板（verifier 只允許發佈 `cmd_vel/verified`、`pqc/verify_event`）。一對多部署要啟用 SROS2 時，`docs/sros2_zh.md`（第 51 行起）指示每台複製 policy、把 enclave 改成 `/robot1/verifier`、topic 改成 `robot1/cmd_vel/verified` 等，啟動時 `robot_id:=robot1 --enclave /robot1/verifier`。
`test_robot_enclave_can_only_publish_its_own_output` 依此實測：robot1 憑證跑 robot_id=robot1 存活、跑 robot_id=robot2 被 SROS2 擋到結束（輸出含被拒的 `robot2/cmd_vel/verified`）。所以 **SROS2 能把每台限制在自己的輸出 topic**；出廠 policy 單機、每台由運維依文件擴充，屬正常 SROS2 部署，不是 `src/` 缺口。

## 7. 需要修改的項目

**就我負責的一對多範圍：沒有需要改 `src/` 的項目。** 上述的設計邊界（robot_id 不入簽章、同 robot_id 只報錯、SROS2 每台模板）都已在 `docs/threat_model_*.md` 與 `docs/sros2_*.md` 誠實記載，且與實測相符。時鐘狀態檔的寫入／讀取檢查由 TTL 討論串評估。

## 8. 限制

只在雲端 x86_64 單機、Fast DDS、UDP 執行；arm64、跨主機、多實機、其他 DDS：未執行。時鐘狀態檔、重放視窗內部、signer 重啟的正確性由 TTL 討論串負責。

## 實際執行的命令（HEAD 388cb3d worktree；先 `review/env/setup.sh` 一次）

```bash
git diff --stat 91b753e 388cb3d -- src/        # 空：src 相同
tests/fixes/run.sh -v                          # 規則 38 / 節點 7 / SROS2 9 全通過
# 可靠度：一對多節點測試連跑 3 次
tests/fixes/run.sh -k test_group_reaches_each_robot_once_and_only_duplicates_are_reported   # x3 全過
# 新功能突變（容器內 sed 改 verifier 後重建，跑一對多節點測試，預期失敗）
#   verified topic 忽略 robot_id -> 失敗
#   event topic 忽略 robot_id   -> 失敗
```
