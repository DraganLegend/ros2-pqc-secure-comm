# ros2-pqc-secure-comm 第 1 階段審查彙整報告

- 日期：2026-12-23。產品基準：`b15ff2d`（`main`），六項審查、六份交叉反駁與本彙整都沒有修改產品程式碼。
- 來源：六份審查與六份反駁的原始檔（commit 見[附錄 A](#附錄-a來源與重現方式)），另加本彙整的少量補測（[`review/phase1-check/`](phase1-check/)）。
- 用語：**PROVEN** 是在本審查環境有實際輸出或可直接由程式碼確認；**NOT PROVEN** 是證據不足；**未執行** 是沒有做。嚴重度是審查者的判斷，不是 CVSS。

## 1. 結論

**在本次測試範圍內，沒有找到不持私鑰就能改變已簽章命令內容的方法，但有 TS-03 這個版本相關的例外。** 問題主要在簽章之外：命令何時有效、給誰、重啟後如何延續，以及誰能發佈輸入與輸出 topic。這不表示系統安全，也不是完整驗證。

最重要的發現：

1. **驗章鏈兩端都可以繞過（P1-01）。** 沒有 DDS 存取控制時，任何節點都能發佈 `/cmd_vel/raw` 讓 signer 代簽，或直接發佈 `/cmd_vel/verified` 完全跳過驗章。這是部署邊界，但文件沒有說明後者。
2. **只重啟 signer，控制命令就會中斷（P1-02，高）。** 不需要攻擊者。新序號從 0 開始，全部被當成重放，直到超過 verifier 記得的最高序號。以 20 Hz 運行一小時後重啟，推算停擺約一小時。
3. **TTL 完全相信時鐘（P1-03、P1-04）。** 未來時間戳一律算成 age 0。時鐘倒退，或有人從遠端開啟 `use_sim_time`，都會使 TTL 失效。
4. **舊命令可能在新命令之後執行（P1-05、P1-07）。** 能延遲封包的攻擊者可讓舊的 go 排在 stop 之後。只能重放的攻擊者平常做不到，但 verifier 若在 TTL 內重啟就可以：補測兩輪共 19/20 次成功。
5. **簽章不綁定接收者（P1-06）。** 信任同一把金鑰、`topic_name` 也相同的另一台機器人，會接受同一筆命令。

**延遲長尾：** 在本環境，原因是 DDS 啟動配對的時間差，PROVEN。發佈端已配對而接收端尚未配對時，第一筆會漏接，約要等「配對時間差 + 70 ms + 11 ms」才補到，後面幾筆也一起等。密碼運算不是原因。README 那次 162.7 ms 的形狀相符，但原因仍是 **NOT PROVEN**。另外，README 的 app_sig 數字是 `age_ns`，不是端到端延遲。

**適用範圍：** 全部結果來自同一類 x86_64 雲端容器、單機、Fast DDS。arm64、跨主機、實機、其他 RMW 與啟用 SROS2 的行為都沒有執行，毫秒數不能套用到機器人。六份反駁沒有完全推翻任何一項，但修正了多項的機制、前提或嚴重度；反駁者使用同一個映像，所以不算跨平台佐證。

## 2. 發現總表

原始 53 項合併為 40 項。原編號：F＝重放、TTL＝時鐘、R＝重啟、TS＝trust store、CB＝canonical、LAT＝延遲。

| 編號 | 發現 | 原編號 | 最終嚴重度 | 狀態 |
|---|---|---|---|---|
| P1-01 | raw 可由任何人送簽；verified 可直接發佈 | TS-09、TS-10 | 設計邊界；未隔離時影響高 | PROVEN |
| P1-02 | 只重啟 signer 造成長時間拒收 | R-01、R-09、TS-08、R-04 的無攻擊者情境 | **高** | PROVEN |
| P1-03 | 未來時間戳算成 age 0；時鐘跳動使 TTL 失效 | TTL-01、TTL-04、R-03 | 中；開機時鐘會落後的平台為高 | PROVEN（模擬時鐘） |
| P1-04 | 可遠端切換 `use_sim_time` 關閉 TTL | TTL-02 | 中 | PROVEN |
| P1-05 | 延遲或重排的舊命令可在新命令之後執行 | F-2、TTL-03 | 中 | PROVEN（條件見內文） |
| P1-06 | 同一命令可被另一台機器人接受 | F-1、CB-01 | 中（有前提） | PROVEN |
| P1-07 | verifier 重啟後，TTL 內的已執行命令可重放 | R-02 | 中 | PROVEN；成功率依環境 |
| P1-08 | 舊 session 的一筆高序號訊息可阻擋新 session | R-04 | 中 | PROVEN |
| P1-09 | 停用金鑰須重啟才生效，換鑰時機不一致 | TS-04、R-08 | 中 | PROVEN |
| P1-10 | `enabled: "false"` 等字串仍視為啟用 | TS-01 | 中 | PROVEN |
| P1-11 | 重複 id 靜默覆蓋；`revoked`、`not_after` 被忽略 | TS-02 | 中 | PROVEN |
| P1-12 | 不檢查公鑰長度，相依版本未固定 | TS-03 | 條件式：前提齊備時高，現行版本未能利用 | 部分 PROVEN |
| P1-13 | 私鑰先以 0644 寫入才改成 0600 | TS-06 | 中 | PROVEN |
| P1-14 | `.gitignore` 漏掉多種私鑰路徑 | TS-12 | 中 | PROVEN |
| P1-15 | 灌送訊息可擠掉合法命令 | F-3 | 中（威脅模型列為非目標） | PROVEN |
| P1-16 | signer 之前的延遲不計入 TTL | TTL-06、LAT-06 | **有分歧**：安全面低，量測面中 | PROVEN |
| P1-17 | 啟動長尾來自 DDS 配對時間差 | LAT-01、LAT-08 | 中 | 本環境 PROVEN；歷史 NOT PROVEN |
| P1-18 | app_sig 的 `e2e_ns` 其實是 `age_ns` | LAT-02 | 中 | PROVEN |
| P1-19 | 遺失一筆，benchmark 就不結束 | LAT-03 | 中 | PROVEN |
| P1-20 | 啟動遺失後，CSV 編號整批錯位 | LAT-04 | 中 | PROVEN |
| P1-21 | 成功率不計遺失，p99 由一次停頓決定 | LAT-05 | 中 | PROVEN |
| P1-22 | NaN 與 Infinity 會通過驗章並轉發 | CB-02 | 低至中 | PROVEN |
| P1-23 | CPU 競爭造成持續性尾端 | LAT-07 | 低 | PROVEN |
| P1-24 | `sign_ns` 固定為 0，`verify_ns` 不是純驗章時間 | LAT-09 | 低 | PROVEN |
| P1-25 | verifier 沒有 TTL 上限 | TTL-05 | 低 | PROVEN |
| P1-26 | age 取樣後的停頓不計入 | TTL-07 | 低 | 結構 PROVEN；自然發生 NOT PROVEN |
| P1-27 | 執行中改 `ttl_ms` 回報成功但無效 | TTL-08 | 低 | PROVEN |
| P1-28 | 兩個 verifier 同時在線時命令執行兩次 | R-05 | 低 | PROVEN |
| P1-29 | verifier 被 `kill -9` 後通訊恢復較慢，特定條件下不恢復 | R-06 | 低 | 現象 PROVEN；根因 NOT PROVEN |
| P1-30 | 啟動時缺 trust store 或私鑰，節點存活但不工作 | R-07 | 低 | PROVEN |
| P1-31 | signer 死亡後不重生，也沒有停止命令 | R-10 | 低 | PROVEN（限 repo 的 launch） |
| P1-32 | 同一簽章可對應多種 wire 表示 | CB-03 | 低 | PROVEN |
| P1-33 | `header` 不在簽章範圍，文件未說明 | CB-04 | 低 | PROVEN |
| P1-34 | 畸形輸入的事件回報不清楚 | CB-06 | 低 | PROVEN |
| P1-35 | 超長字串與控制字元原樣進入事件 | CB-07 | 低 | PROVEN |
| P1-36 | 不檢查金鑰與 store 的檔案權限 | TS-05 | 低 | PROVEN |
| P1-37 | 金鑰工具覆寫整份 store；路徑無限制 | TS-07、TS-11 | 低 | PROVEN |
| P1-38 | 重放視窗每筆 O(W) 重建 | F-4 | 低 | PROVEN |
| P1-39 | 既有測試抓不到 16 種編碼突變中的 14 種 | CB-08 | 資訊 | PROVEN |
| P1-40 | 其他資訊項：序號 2^64、無 domain separation、SIGTERM 離開碼 1 | F-5、CB-05、R-11 | 資訊 | 事實 PROVEN；跨協定重用 NOT PROVEN |

### 2.1 主要發現的內容

檔名對應：`verifier_node.py`、`signer_node.py`、`latency_runner.py` 在 `src/ros2_pqc_{verifier,signer,bench}/` 的同名套件目錄；`key_store.py`、`replay_window.py`、`oqs_backend.py`、`generate_demo_keys.py`、`adapters/twist_adapter.py` 在 `src/ros2_pqc_crypto/ros2_pqc_crypto/`。重現欄的 `[..]` 代號見附錄 A。

**P1-01 驗章鏈兩端可繞過**
- 位置：`signer_node.py:65-71`、`:73-112`；`verifier_node.py:79`；`verified_cmd_echo.py:21`。
- 前提：攻擊者能加入同一 DDS domain，且沒有存取控制。repo 沒有提供 SROS2 policy。
- 影響：不需要私鑰即可控制下游。直接發佈 verified 時也不會產生 `VerificationEvent`。在這種部署下，本報告多數攻擊不會再增加攻擊者的能力。
- 重現：`[TS]` 的 `repro_nodes.py oracle`。
- 反駁結果：維持。反駁者只核對程式碼與文件；本彙整用原腳本重跑，結果相同。raw 屬文件已說明的邊界，verified 則沒有說明。

**P1-02 只重啟 signer 造成長時間拒收**
- 位置：`signer_node.py:46`、`:113`；`replay_window.py:23-31`；`verifier_node.py:141-143`。
- 前提：signer 重啟而 verifier 沒有重啟。換鑰但沿用同一 `key_id` 也一樣。不需要攻擊者。
- 影響：拒收筆數 = verifier 記得的最高序號 H + 1（視窗沒有缺號時），時間 = (H+1) / 重啟後頻率。停擺期間再重啟會從頭計算，所以反覆 crash 的 signer 可能一直無法恢復。視窗內若有缺號，停擺中會零星放行幾筆新命令。
- 重現：`[RS] run.sh r1a r1b r1c r1d r1e r1f`；`[RS-R] ./one.sh udp rebut r01`。
- 反駁結果：修正算法，嚴重度維持高。端到端最多測到 H=3001；72,000 筆只在 `ReplayWindow` 元件測過；實際運行一小時：未執行。

**P1-03 未來時間戳與時鐘跳動**
- 位置：`verifier_node.py:88-90`（`max(0, ...)`）、`:138-141`；`replay_window.py:18`。
- 前提與影響分三種：
  - signer 時鐘快 D：能扣留訊息的攻擊者可把有效期延長為 TTL + D，而且 `age_ns` 顯示 0。
  - verifier 時鐘倒退到訊息的 `source_stamp + TTL` 以前：**未曾接受過**的訊息可通過，不需重啟；**已接受過**的訊息還需要 verifier 重啟。
  - 時鐘前跳：合法命令被判 EXPIRED，只影響可用性。
- 重現：`[TTL] run.sh skew rollback forward`；`[RS] run.sh r4`；`[RS-R] ./one.sh udp rebut r03`。
- 反駁結果：TTL-01、TTL-04 維持；R-03 修正前提並建議高改中。真實主機改時鐘、無 RTC 開機：未執行。

**P1-04 可遠端切換 `use_sim_time`**
- 位置：`verifier_node.py:88`、`signer_node.py:83`；兩個節點都沒有限制這個參數。
- 前提：攻擊者能呼叫節點的參數服務，不需私鑰。
- 影響：verifier 切換後若沒有 `/clock`，所有訊息 age 為 0。對 signer 則可取得未來 365 天的合法簽章。誤設也會無聲發生。
- 限制：重放視窗仍有效。所以要讓**已執行過**的命令再次通過，還需要 verifier 重啟；沒有重啟時，可用的是被扣留或從未送達的訊息。
- 重現：`[TTL] run.sh simparam simsigner`；`[TTL-R] run_probe.sh`。
- 反駁結果：維持。反駁者證明關閉 TTL 本身不需重啟。SROS2 能否擋下：未執行。

**P1-05 舊命令在新命令之後執行**
- 位置：`replay_window.py:26-31`（接受視窗內較舊但未見過的序號）；`verifier_node.py:138-147`（依到達順序發佈）。
- 前提：接受 stop 時，這個 verifier 的視窗裡沒有該筆 go，且 go 仍在 TTL 與 64 筆視窗內。
- 影響：最後生效的是舊命令，直到下一筆命令到達。
- 重現：`[TTL] run.sh reorder`；`[RP-R] m_f2.py mitm`；`[P1] check.py reorder_restart`。
- 結果：可延遲封包的攻擊者 20/20；只能重放且節點正常運作 0/20，本彙整另測 0/40；verifier 在 stop 後立即重啟 19/20（此情境與 P1-07 同因）。
- 反駁結果：行為維持。反駁者的「只能重放就不可能」**不採用**，理由見 [3.1](#31-本彙整改變的裁決)。

**P1-06 跨機器人重放**
- 位置：`twist_adapter.py:38-54` 沒有接收者欄位；`verifier_node.py:46`、`:75`、`:124` 使用自己的 `topic_name` 參數，不是實際 topic；`replay_window.py:18` 只在行程內有效。
- 前提：目標 verifier 信任該 `(source_id, key_id)`、`topic_name` 參數相同、訊息在 TTL 內。repo 出貨組態是單機，沒有描述多機部署。
- 影響：給 A 的命令可原封不動讓 B 執行，不能改內容。remap 與 namespace 都不會改變被簽的名稱。
- 重現：`[RP] t4_scope.py`；`[CB] t4_binding.py`；`[P1] check.py keys`。
- 反駁結果：兩份反駁都維持。緩解條件經補測修正，見 3.1。

**P1-07 verifier 重啟後可重放**
- 位置：`verifier_node.py:52`、`:138-141`；`config/signer.yaml:8`。
- 前提：攻擊者可旁聽並發佈 `/cmd_vel/signed`；verifier 重啟並在 TTL 到期前就緒。
- 影響：每次重啟，TTL 內的舊命令最多可再執行一次。
- 重現：`[RS] run.sh r2a r2a2 r2b r2a3 r2c`；`[RS-R] ./one.sh udp rebut r02 KILL 0 12`。
- 結果：TTL 500 ms、UDP、SIGKILL 後立即重啟為 15/15 與 12/12。同機預設傳輸加 SIGINT，原報告 2/15，反駁者 0/20，差異原因 NOT PROVEN。結論是成功率低，但不能說是 0。
- 反駁結果：修正條件，嚴重度不變。

**P1-08 舊高序號阻擋新 session**
- 位置：`replay_window.py:26-33`；`signer_node.py:46`。
- 前提：兩端都重啟，且新 verifier 先接受一筆 TTL 內的舊訊息，序號為 H。
- 影響：新 session 的 0 到 H-64 被拒收。
- 重現：`[RS] run.sh r3a r3b r3c`；`[RS-R] ./one.sh udp rebut r04 6`（預設 TTL、UDP，5/6 次）。
- 反駁結果：維持。預設共享記憶體傳輸：未執行。

**P1-09 停用與換鑰的生效時機**
- 位置：`verifier_node.py:54-55`（store 只讀一次）；`key_store.py:80`（公鑰每筆重讀）；`signer_node.py:53`。
- 前提：操作者在節點執行中停用或更換金鑰。
- 影響：改成 `enabled: false` 或刪除條目後，verifier 重啟前仍接受該金鑰。執行中改 `trust_store_path` 也回報成功但無效。沿用 `key_id` 換鑰會立即 SIG_INVALID，重啟 signer 後再進入 P1-02。
- 重現：`[TS] repro_nodes.py revoke swap perm_and_param`；`[RS-R] ./one.sh udp rebut keys`。
- 反駁結果：TS-04 維持；R-08 修正。移走公鑰檔會立即使該金鑰失效，不需重啟，但 repo 沒有記載。

**P1-10 `enabled` 型別**
- 位置：`key_store.py:55`。前提：部署者把布林值寫成字串。
- 影響：`"false"`、`disabled`、`revoked` 都仍啟用，沒有警告。未加引號的 `false`、`no`、`off` 正常停用。
- 重現：`[TS] repro_store.py`、`repro_nodes.py quoted_false`。反駁結果：維持。

**P1-11 重複 id 與未知欄位**
- 位置：`key_store.py:46-66`。前提：手動合併或自動產生 store。
- 影響：後一筆靜默覆蓋前一筆；寫 `revoked: true` 沒有效果也沒有警告。
- 重現：`[TS] repro_store.py`。反駁結果：維持。金鑰輪替屬文件的非目標，主要缺陷是靜默覆蓋。

**P1-12 公鑰長度與相依版本**
- 位置：`key_store.py:80`、`oqs_backend.py:31-33`、`Dockerfile:34`。
- 前提須同時成立：公鑰檔變成空檔，或只剩前 32 bytes；映像含沒有長度檢查的舊 liboqs-python。能寫入公鑰檔的攻擊者直接換成自己的公鑰即可，不需要這個漏洞。
- 影響：前提成立時，只能發佈訊息的攻擊者不需私鑰就能偽造通過。

| 說法 | 狀態 |
|---|---|
| 產品不檢查公鑰長度，且 liboqs-python 未固定版本 | PROVEN，反駁者獨立確認 |
| 2026-05-02 的 wrapper（`9ab93b6`）沒有長度檢查；`4c3b30a`（2026-10-28）才加入 | PROVEN，反駁者以 git 歷史獨立確認 |
| 現行 wrapper 會拒絕空公鑰檔 | PROVEN，兩方確認 |
| 舊 wrapper 下偽造可通過 | PROVEN，但只有原作者的腳本。本彙整重跑同一腳本結果相同；反駁者**沒有**重做偽造，所以不算獨立重現 |
| repo 目前或過去發佈的映像可被利用 | NOT PROVEN |

- 重現：`[TS] run.sh`（`store_old_wrapper`、`node_empty_pub_old_wrapper`）。反駁結果：維持事實，不採用無條件的「高」。

**P1-13 私鑰權限窗口**
- 位置：`generate_demo_keys.py:41-42`。前提：同主機有其他使用者，`signer/` 目錄可進入（預設 0755）。
- 影響：`chmod` 前，完整 2560-byte 私鑰已是 0644，實測 `nobody` 能讀到。
- 重現：`[TS] repro_store.py`（命中次數隨排程變動，本彙整重跑為 3/200）。反駁結果：維持；反駁者提到因屬 demo 工具，可保守列為低至中。

**P1-14 `.gitignore` 範圍**
- 位置：`.gitignore:40-47`；`src/keys/signer/README.md:5`。前提：備份到子目錄、使用其他 `--keys-dir` 或副檔名。
- 影響：私鑰可能被誤 commit。目前所有分支的歷史中沒有 `.key` 或 `.pem` 檔。
- 重現：`git check-ignore -v src/keys/signer/backup/x.key demo_keys/signer/mldsa44_private.key src/keys/signer/mldsa44_private.key.bak`（沒有輸出即未忽略）。反駁結果：維持，本彙整重驗相同。

**P1-15 灌送排擠合法命令**
- 位置：`verifier_node.py:62-78`（單一 callback，佇列深度 10）、`:132`、`:135`。前提：能發佈 `/cmd_vel/signed`。
- 影響：10 Hz 下 60 筆合法命令，無灌送時全數送達；錯誤 digest 灌送時 0 筆，錯誤簽章灌送時 2 筆。stop 遺失時，最後執行的可能是 go。
- 重現：`[RP-R] m_f3.py none|cheap|expensive 10`；`[P1] check.py reorder_flood`。
- 反駁結果：結論維持，機制修正。不觸發驗章的灌送也一樣嚴重，所以不能歸因於驗章成本。佇列深度與 CPU 各占多少：NOT PROVEN。

**P1-16 signer 之前的延遲**
- 位置：`signer_node.py:60-64`、`:83-84`、`:102`；`verifier_node.py:88-90`。
- 前提：signer 停頓、過載，或 raw 路段延遲。`Twist` 沒有時間欄位，signer 無從得知。
- 影響：舊命令得到新時間戳並通過 TTL。實測延遲 3.0 秒與 6.8 秒的命令仍被接受，`age_ns` 只有數毫秒。
- 重現：`[TTL] run.sh rawstale`；`[LAT-R] chain.py`。
- 反駁結果：行為由兩組獨立測試確認。嚴重度分歧見 [3.2](#32-保留的分歧)。

**P1-17 啟動長尾**
- 位置：`latency_runner.py:63`、`:68-80`；`bench_app_sig.launch.py:37-65`；`signer_node.py:60-71`；`verifier_node.py:62-78`。
- 前提：節點啟動後不等配對就發佈。影響：最前面幾筆延遲約 80 至 150 ms，或直接遺失。
- 重現：`[LAT] run_product_bench.sh`、`run_matrix.py`；`[LAT-R] run.sh`。
- 反駁結果：因果維持，修正停頓長度的算法。詳見第 4 節。

**P1-18 `e2e_ns` 其實是 `age_ns`**
- 位置：`latency_runner.py:112`，對照 `:89`；`README.md:33`。前提：使用現有 benchmark 或引用 README 的比較。
- 影響：不含 signer 之前與驗章之後的時間，不能與 plain 相減。暖機後 `age_ns` 約為真實值的 48%，CPU 競爭時單筆比例約在 0.12 至 0.84，所以不能當換算係數。
- 重現：`[LAT] extra_stats.py`；`[LAT-R] runner_feed.py`。反駁結果：維持。

**P1-19 benchmark 不結束**
- 位置：`latency_runner.py:138-140`、`:149-150`；`scripts/run_and_plot_benchmark.py:45`。前提：任一段遺失一筆。
- 影響：自動化流程卡住。產品 benchmark 20 次中出現 2 次。
- 重現：`[LAT] repro_hang.sh`；`[LAT-R] runner_feed.py`。反駁結果：維持。

**P1-20 CSV 編號錯位**
- 位置：`latency_runner.py:73`、`:78`、`:100-101`；`signer_node.py:103`、`:113`。前提：signer 漏收開頭的訊息，或中途重啟。
- 影響：CSV 的缺號不是實際遺失的那一筆。目前延遲值不受影響；若只改 P1-18 而不改這項，會產生假延遲。
- 重現：同 P1-19。反駁結果：維持。歷史 CSV 缺的是 0，不屬於這種錯位。

**P1-21 成功率與百分位數**
- 位置：`scripts/run_and_plot_benchmark.py:92`、`:263-272`；`docs/benchmark_summary.md:8-10`。前提：有遺失。
- 影響：歷史執行至少送出 100 筆、記錄 99 筆，卻寫 100%。p99 的 116.083 ms 來自開頭那次停頓，去掉前四筆後為 7.451 ms。啟動與穩態應分開報告，不是刪掉資料。
- 重現：`[LAT] history.py docs/benchmark_app_sig.csv`；`[LAT-R] summary_check.py`。
- 反駁結果：修正。驗證失敗有計入成功率，只有遺失沒有。

### 2.2 低風險與資訊項

| 編號 | 位置 | 前提 | 影響 | 重現 | 反駁結果 |
|---|---|---|---|---|---|
| P1-22 | `twist_adapter.py:47-52`、`verifier_node.py:145-147` | 上游送出非有限值 | 下游收到標示為已驗證的 NaN 或 Inf；真實控制器反應未執行 | `[CB] t4_binding.py` | 維持，並確認到達 `verified_cmd_echo` |
| P1-23 | `signer_node.py:122`、`verifier_node.py:171` | 4 vCPU 加 8 個 burner | 暖機後 p99 由 3.30 升到 17.20 ms | `[LAT] run_matrix.py /tmp/x 10 warm warm_burn8` | 維持，另一套程式重現 |
| P1-24 | `latency_runner.py:109`、`verifier_node.py:87`、`:152` | 用 CSV 推算密碼成本 | `verify_ns` p50 0.365 ms，純驗章 0.095 ms | `[LAT] extra_stats.py` | 維持；`sign_ns` 限制 README 已揭露 |
| P1-25 | `signer_node.py:33`、`:42`；`verifier_node.py:138` | signer 誤設或設定遭竄改 | 可簽出約 49.7 天有效的命令 | `[TTL] run.sh ttlmax` | 維持 |
| P1-26 | `verifier_node.py:88`、`:113`、`:135`、`:147` | verifier 在處理途中停頓 | 發佈時已超過 TTL 仍判 OK | `[TTL] run.sh boundary`（B16，注入停頓） | 維持 |
| P1-27 | `signer_node.py:42` | 執行中改參數 | 操作者誤以為已縮短 TTL | `[TTL] run.sh ttlparam` | 維持 |
| P1-28 | `verifier_node.py:52`、`:79`、`:147` | 滾動重啟或熱備援 | 送 20 筆收到 40 筆 | `[RS-R] ./one.sh udp rebut r05` | 中改低；下游若累計命令應回到中 |
| P1-29 | 非產品程式碼；使用 Fast DDS 預設共享記憶體 | verifier 被 SIGKILL | 產品組態約 1.5 至 3.0 秒恢復；同 topic 有深度 1000 的 publisher 時 14/20 次不恢復 | `[RS-R] ./one.sh default rebut r06 12`、`shm_matrix.py` | 中改低；原測試程式的深佇列放大了現象 |
| P1-30 | `signer_node.py:52-58`、`:74-75`；`verifier_node.py:54-60`、`:109-111` | 啟動瞬間檔案不可讀 | 檔案恢復後仍須重啟；不會誤放行 | `[RS] run.sh r5` | 修正：公鑰檔缺失會自行恢復 |
| P1-31 | `app_sig.launch.py:20-33` | signer 被 SIGKILL | 下游收不到歸零命令；底盤行為未執行 | `[RS] run.sh r7` | 維持 |
| P1-32 | `verifier_node.py:89`、`:100`、`:114-115` | 能改寫 signed 訊息 | 時間別名與 NUL 附加仍通過；命令、序號與 TTL 不變 | `[CB] t2_verifier.py` | 維持；嘗試延長 TTL 失敗 |
| P1-33 | `twist_adapter.py:38-53`、`signer_node.py:98` | 日後有元件讀取 `header` | 可任意修改而不被發現；目前無元件使用 | `[CB] t2_verifier.py` | 維持 |
| P1-34 | `verifier_node.py:89`、`:122`、`:148-150` | 負時間戳，或無法解碼的封包 | 前者回報 INTERNAL_ERROR；後者沒有事件 | `[CB] t2_verifier.py`、`t3_cdr_fuzz.py 1 0 lengths` | 維持；本彙整修正規格依據，見 3.1 |
| P1-35 | `verifier_node.py:102`、`:120`、`:158-160` | 能發佈 signed | 4 MiB 字串與 ANSI 控制碼原樣進入事件 | `[CB] t2_verifier.py` | 維持 |
| P1-36 | `key_store.py:13-17`、`:33-41` | 部署權限過寬 | 0777 仍載入且無警告 | `[TS] repro_nodes.py perm_and_param` | 維持 |
| P1-37 | `generate_demo_keys.py:21-56`；`key_store.py:91-99` | 重複使用工具，或能寫 store | 舊條目全被取代；覆寫期間可讀到不完整公鑰；公鑰可在 store 目錄外 | `[TS] repro_store.py` | 維持 |
| P1-38 | `replay_window.py:35-38` | 視窗設很大 | W=65536 約 1.9 至 2.5 ms/筆；預設 64 約 3 µs | `[RP] t1_window_unit.py` | 維持 |
| P1-39 | `test/test_crypto_core.py:32-41` | 日後修改編碼 | 誤刪 `ttl_ms`、`topic_name` 等欄位，測試仍通過 | `[CB] t5_mutation.py` | 維持 |
| P1-40 | `twist_adapter.py:45`；`oqs_backend.py:27-33`；`signer_node.py:121-124`、`verifier_node.py:170-173` | 序號到 2^64；同一金鑰另作他用；以 SIGTERM 停止 | 分別為停止簽章、跨協定混淆、監管程式誤判失敗 | `[RP] t3_signer_overflow.py`、`[CB] t2_verifier.py`、`[RS] run.sh r6a` | 維持 |

## 3. 不一致處與裁決

### 3.1 本彙整改變的裁決

| 爭點 | 兩方說法 | 採用 | 依據 |
|---|---|---|---|
| 只能重放的攻擊者能否造成 stop 後接 go（P1-05） | 原報告：NOT PROVEN。反駁：0/20，「不可能」 | **兩方都修正：正常運作時未成功，但並非不可能** | 0/20 只測了 go 已被接受的情況。`replay_window.py:23-31` 只看該 verifier 是否見過序號，所以視窗被清空就能重放。補測 verifier 重啟：19/20 成功 |
| 灌送能否讓攻擊者先擠掉 go，再重放造成反轉（P1-05） | 兩方都沒有成功 | **NOT PROVEN** | 程式邏輯允許，但原報告 0/25、補測 0/40。灌送通常也把 stop 擠掉，那屬於 P1-15 |
| per-robot 金鑰是否「完全緩解」跨機器人重放（P1-06） | 反駁：可完全緩解 | **不採用。各機的 trust store 也必須分開** | 補測：B 的 store 同時含 A 的金鑰時，A 簽的命令在 B 得到 OK；B 只含自己的金鑰時為 KEY_NOT_TRUSTED。兩把都在但 `topic_name` 不同時為 DIGEST_MISMATCH |
| 負時間戳回報是否「不符規格」（P1-34） | 兩方都說規格要求 SCHEMA_ERROR | **改為規格未定義** | `docs/message_spec_zh.md:80` 只要求發出事件，文件沒有規定負時間戳對應哪個代碼 |
| TS-08 的行號 | 反駁引用 `replay_window.py:80` | **應為 `:20-21`** | 該檔只有 39 行，不影響結論 |

### 3.2 保留的分歧

- **P1-16 的嚴重度。** TTL 審查與反駁都評低，理由是 `source_stamp` 本來就定義為簽章時間。延遲審查與反駁都評中，但把安全嚴重度交給 TTL 討論串。行為沒有爭議，差別在評定角度；若底盤沒有自己的逾時保護，低可能偏輕，這點沒有證據可裁決。
- **P1-07 在同機預設傳輸下的成功率。** 原報告 2/15（另一次未存檔為 4/15），反駁者 0/20（另有未存檔的 0/57）。就緒時間貼近 500 ms，原因 NOT PROVEN。
- **P1-03 的嚴重度。** 採用反駁者的「中」，但目標機器人開機時是否會保存或校正時間未知，所以保留「高」的條件。

### 3.3 採用反駁者修正的項目

| 項目 | 原說法 | 採用的說法 | 依據 |
|---|---|---|---|
| R-01 | 停擺約等於先前運行時間 | (H+1) / 重啟後頻率 | 前一段只跑 0.2 秒，仍拒收 303 筆 |
| R-03 | 時鐘落後與重啟缺一不可 | 只對已接受過的訊息成立 | 未接受過的 5 筆，未重啟也得到 OK；TTL-04 結果一致 |
| R-05 | 中 | 低 | 需操作者主動執行兩個，內容仍合法且未過期 |
| R-06 | 中，永久失聯 | 低，產品組態會恢復 | 佇列深度 10 時 0/44 失聯；深度 1000 時 14/20 |
| R-07 | 缺金鑰檔即永久不工作 | 公鑰檔除外 | `key_store.py:80` 每筆重讀，實測恢復 |
| R-08 | 兩者都重啟才恢復；停用只能靠重啟 | 只重啟 signer 最終也會恢復；移走公鑰檔可立即停用 | 實測首個 OK 為 seq 40；移走後為 INTERNAL_ERROR |
| F-3 | 主因是強迫驗章 | 不限驗章 | 不觸發驗章的灌送同樣擠掉命令。反駁者所說的「單執行緒加佇列深度」是合理推論，沒有分離測試 |
| TS-03 | 高 | 條件式 | 見 P1-12 |
| TTL-02 | 影響以重啟加重放呈現 | 關閉 TTL 不需重啟 | `ttl02_probe.py`；重放視窗的限制見 P1-04 |
| LAT-01 | 等 70 ms | 配對時間差 + 70 ms + 約 11 ms | C++ 探針直接記錄兩端配對時刻 |
| LAT-05 | 失敗與遺失都不計 | 只有遺失不計 | 未修改的 `summarize_mode`：一筆失敗為 97.5% |
| LAT-06 | 超過 500 ms 未執行 | 已證明約 3.0 秒仍被接受 | signer 暫停測試 |
| LAT-08 | 沒有證據支持預先運算加重長尾 | 弱證據，因果 NOT PROVEN | 13/30 對 5/30，p=0.047，未校正多重比較 |

## 4. 延遲長尾的因果證據

**機制：** 啟動時，發佈端先完成配對並送出第一筆，接收端尚未配對，因此拒收。接收端配對後，要等 `initialAcknackDelay`（預設 70 ms）才要求重傳。RELIABLE 按順序交付，後面準時到達的幾筆也一起等，所以呈現遞減的長尾。

> 首筆停頓 ≈（接收端配對時刻 − 首筆發佈時刻）+ 70 ms + 約 11 ms

| 檢驗 | 結果 | 判讀 |
|---|---|---|
| 未修改的產品 benchmark，20 次 | 5 次出現同型長尾，最大 108.0 ms | 可重現 |
| 等配對完成才發佈 | 0/30；預設設定三組合計 25/90 | 長尾消失 |
| 純 C++、無產品程式碼，記錄兩端配對 | 首筆晚於接收端配對者：兩輪 0/316 受阻；早 2 ms 以上者 69/70 受阻 | 直接支持機制；唯一例外屬輪詢誤差 |
| `initialAcknackDelay` 改為 10 / 70 / 200 ms | 配對後 20.8 / 81.0 / 211.0 ms 收到 | 隨設定平移 |
| 把簽驗章換成固定值 | 仍有 8/30 | 排除密碼運算 |
| 首次簽章與驗章 | 最大 2.9 與 0.15 ms | 不足以造成 100 ms |
| 發佈頻率 5 / 20 / 100 Hz、只發一筆 | 配對後都約 81 ms | 排除發佈週期 |

三組合計的檢定（p=0.0004）樣本不均質，只當輔助；主要證據是第三、四列。

**歷史 CSV：** 前四筆推算都在 162.7 至 166.6 ms 時處理，是一次停頓，不是四個離群值。若當時的配對時間差約 82 ms，公式可得到 162.7 ms，但沒有當時的 DDS 紀錄。verifier 在開始處理前停頓也會產生同樣形狀。所以是 **NOT PROVEN**。

**其他會產生尾端的原因：** CPU 競爭（P1-23，散布全程）；行程暫停（P1-16，配對完成後仍可達數秒）；verifier 被 SIGKILL 後恢復（P1-29）。等待配對只能消除啟動長尾。

**未解部分，皆 NOT PROVEN：**
- 配對時間差為何常落在 65 至 70 ms。
- 約 11 ms 是否就是兩個 5 ms 的回應延遲；只由原始碼推論。
- 新啟動的 verifier 60 次中有 6 次超過 1.5 秒才收到首個事件，最長約 3.0 秒。這段期間的命令不會出現在延遲統計。
- 晚加入測試曾有一次首筆 `age_ns` 為 365.4 ms。
- signer 暫停後，實際延遲有時變成約 3.0 秒；與 `heartbeatPeriod` 預設值相符，但沒有介入實驗。
- 較長的公告週期是否增加遺失（11/30 對 4/30，p=0.072）。

## 5. 已檢查且在測試範圍內未發現問題

| 項目 | 測試範圍 | 反駁抽查 |
|---|---|---|
| 不持私鑰改變命令 | 六個分量、stamp、sequence、ttl、source、key、schema、version 逐一修改，全部被拒 | 以自寫編碼器重測，維持 |
| 編碼可唯一解碼、符合規格 | 隨機 50,000 組，0 碰撞、0 差異 | 只做邊界的靶向測試，維持 |
| 演算法降級 | `sig_scheme`、`hash_scheme` 其餘各 255 個值全拒 | 重跑維持 |
| 重放視窗邏輯 | 320,000 次隨機輸入與參考模型一致；10 萬筆後仍為 64 個元素 | 重跑維持 |
| 偽造、過期或未受信任的高序號不會推高視窗 | 四種無效訊息 | 以不同方法重測，維持 |
| 身分張冠李戴 | A 冒充 B、跨 topic、跨 source 混搭，全部被拒 | 程式碼核對，維持 |
| TTL 單位與邊界 | 等於 TTL 接受，多 1 ns 拒絕；0 與 2^32-1 | 重跑維持 |
| DDS 補送舊訊息給重啟後的節點 | 20 筆、預存 10 筆，皆收到 0 筆 | 另測 30 筆，維持 |
| 兩端乾淨重啟 | 21 筆皆 OK | 另測 20 筆，維持 |
| 缺檔或壞 store 時誤放行 | 缺檔、語法錯誤、錯誤型別、未知演算法，皆拒絕 | 維持。私鑰翻轉 1 byte 仍可驗證，所以損毀不一定會被發現 |
| YAML 反序列化執行程式碼 | `python/object` tag 被拒 | 程式碼核對，維持 |
| 畸形封包使 verifier 崩潰 | CDR fuzz 785 筆、偽造長度 24 種，0 崩潰 | 沒有重跑；筆數少，只能發現淺層問題 |
| 已 commit 的私鑰 | 全部 git 歷史，無 `.key`、`.pem` 或 2560-byte 檔案 | 維持 |

## 6. 未執行項目

- **平台：** arm64（教學的目標平台）、跨主機、實機、Cyclone DDS 等其他 RMW。原樣使用 repo 的 Dockerfile 建置也未執行，審查映像略去遞迴刪除並固定 liboqs-python 版本。
- **存取控制：** SROS2 啟用後的任何行為，包括能否擋下 P1-01 與 P1-04。
- **時鐘與電源：** 真實 NTP 攻擊、主機改時鐘、無 RTC 開機、斷電。
- **攻擊條件：** 在真實網路上扣留 DDS 封包（以 topic 轉送代替）；攻擊者自行促成 verifier 重啟；分鐘級灌送。
- **下游：** 真實控制器對 NaN、命令中斷或重複命令的反應；C++ 訂閱端。
- **其他：** 實際運行一小時後重啟 signer；coverage-guided fuzz；歷史 benchmark 的主機環境。

## 7. 第 2 階段建議

以下都是建議，沒有實作或測試。效果欄是依程式碼的推論，須由所列驗收項目證明。

| 優先 | 建議 | 對應 | 驗收方式與注意事項 |
|---|---|---|---|
| 1 | 決定部署邊界：用 SROS2 或網路隔離限制 raw、signed、verified 與參數服務；文件寫明 verified 不受應用層保護 | P1-01、P1-04、P1-15 | 未授權節點的發佈與參數呼叫被拒 |
| 1 | 簽章內容加入 signer 的 session 識別；verifier 拒絕早於自身啟動時間的命令 | P1-02、P1-07、P1-08 | 重跑 r1、r2、r3 與 `reorder_restart`。須先定義如何判斷新舊 session，否則攻擊者可重放舊 session；時間比較仍依賴 P1-03 |
| 1 | 拒絕超過容許值的未來時間戳；拒絕執行中切換 `use_sim_time`；時鐘未就緒時不接受命令 | P1-03、P1-04 | 重跑 skew、rollback、simparam、r4。容許值須依實機時鐘誤差決定 |
| 1 | 速度命令改為只接受更高的序號 | P1-05 | reorder 與 mitm 情境的舊 go 被拒。不能取代 session 設計 |
| 2 | 每台使用自己的金鑰，**且** trust store 只列該機應信任的來源；或在簽章內容加入接收者 | P1-06 | 重跑 `check.py keys` 與 t4 |
| 2 | 載入公鑰時檢查長度；固定 liboqs-python 版本 | P1-12 | 空檔與截斷檔在新舊 wrapper 下都被拒 |
| 2 | trust store 嚴格驗證型別、重複 id 與未知欄位；提供重載，或明寫須重啟 | P1-09、P1-10、P1-11 | 錯誤設定應在啟動時失敗並說明原因 |
| 2 | 私鑰以 0600 直接建檔；擴大 `.gitignore` | P1-13、P1-14 | 其他使用者讀取為 0 次；`check-ignore` 涵蓋所列路徑 |
| 2 | 啟動時等配對完成才發佈命令 | P1-17 | 長尾執行數與遺失數，對照現況 |
| 3 | 修正 benchmark：以命令編號配對、量測真實端到端、加逾時、分列遺失與啟動階段 | P1-18 至 P1-21、P1-24 | P1-18 與 P1-20 要一起改；另加不簽章的跨行程對照組 |
| 3 | verifier 加 TTL 上限與 `isfinite` 檢查；raw 改用帶時間戳的訊息，或由底盤做逾時停止 | P1-16、P1-22、P1-25、P1-31 | 重跑 ttlmax、rawstale、t4 |
| 3 | 加入固定的編碼測試向量；截短事件字串；補齊文件 | P1-32 至 P1-35、P1-39 | 16 種突變都應被測出 |
| 3 | 在 arm64 實機與跨主機重跑 r1、r2、r8 與長尾測試 | 第 6 節 | 確認哪些數字可套用 |

## 附錄 A：來源與重現方式

| 代號 | 主題 | 分支 `claude/project-thread-` | commit | 目錄 |
|---|---|---|---|---|
| ENV | 環境 | wj9zgh | `d9d8b23` | `review/env/` |
| RP / RP-R | 重放／反駁 | 3zbpfh / kiei3q | `f6f7c49` / `a8783d1` | `review/replay/` / `review/replay-rebuttal/` |
| TTL / TTL-R | TTL／反駁 | rdzm67 / 3zbpfh | `019f866` / `ba3e8ed` | `review/ttl-clock/` / `review/ttl-rebuttal/` |
| RS / RS-R | 重啟／反駁 | kiei3q / rdzm67 | `b381243` / `6457038` | `review/restart/` / `review/rebuttal-restart/` |
| TS / TS-R | trust store／反駁 | ohsdyt / 3bdtlh | `8eb6828` / `60ed2c0` | `review/trust-store/` / `review/trust-store-rebuttal/` |
| CB / CB-R | canonical／反駁 | h9snv0 / ohsdyt | `3a696e5` / `c78ccd4` | `review/canonical/` / `review/canonical-rebuttal/` |
| LAT / LAT-R | 延遲／反駁 | 3bdtlh / h9snv0 | `064e1ea` / `2ceaa37` | `review/latency/` / `review/latency-rebuttal/` |
| P1 | 本彙整補測 | hq6jfd | 本報告所在 commit | `review/phase1-check/` |

```bash
git fetch origin claude/project-thread-kiei3q
git worktree add ../review-rs b381243          # 換成上表的 commit
cd ../review-rs && review/env/setup.sh         # 建立映像，只需一次
review/restart/run.sh r1a r2a2                 # 換成該目錄的 run.sh
```

單獨列出的 `.py` 多數須在容器內執行，由該目錄的 `run.sh` 啟動；直接執行 `run.sh` 即包含它們。LAT 的容器步驟見該目錄 `REPORT.md`，RS-R 先執行一次 `run_all.sh`（會建立 `ros2-pqc-ttl:humble` 映像），之後才能用 `one.sh` 跑單一情境。

## 附錄 B：本彙整實際做了什麼

- 讀完 12 份報告與環境說明，對照 `b15ff2d` 核對本報告引用的產品行號。
- 對照原始輸出抽查重放、重啟、TTL、延遲與 canonical 的主要數字。沒有重跑延遲、重啟、TTL 與 canonical 的完整測試。
- **新執行：** `review/phase1-check/run.sh`，約 1 分鐘，輸出在 [`results-2026-12-23.txt`](phase1-check/results-2026-12-23.txt)。首版腳本有參數解析與就緒判斷錯誤，三個重排情境沒有結果；修正後跑了兩輪。
- **重跑：** trust store 原報告的 `run.sh`，未修改，全部與原報告相符，輸出在 [`trust-store-rerun-2026-12-23.txt`](phase1-check/trust-store-rerun-2026-12-23.txt)。這是同一腳本，不算獨立佐證。
- 測試金鑰只在容器內產生，沒有 commit。
