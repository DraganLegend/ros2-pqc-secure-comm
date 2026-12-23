# 交叉反駁：TTL 與時鐘處理審查

- 對象：`claude/project-thread-rdzm67` commit `019f866`，`review/ttl-clock/REPORT.md`（TTL-01…08）。
- 任務：由非原作者獨立嘗試**推翻**每一項，核對行號、質疑前提與嚴重度、尋找替代解釋，並自寫測試。不修改對方報告。
- 產品基準：`b15ff2d`（main），未改 `src/`。環境：`review/env/` 的 `ros2-pqc-review:humble` + 對方的 `review/ttl-clock/Dockerfile`（加 libfaketime）。
- 我做了什麼：(1) 逐行核對所有引用行號；(2) 完整重跑對方 `boundary` 與 12 個 e2e 情境；(3) 針對 TTL-02 另寫獨立探針 `ttl02_probe.py`，刻意拆解其因果；(4) 抽查「已檢查無問題」表。
- 證據分級：PROVEN＝本次實際觀察；NOT PROVEN＝合理但未穩定重現；未執行＝未測。
- **重要聲明**：我未能推翻任何一項。「無法推翻」不等於「保證正確」。本反駁測試的範圍見文末「我未測的部分」。

## 裁決總表

| 編號 | 原嚴重度 | 裁決 | 嚴重度 | 本次狀態 |
|---|---|---|---|---|
| TTL-01 未來時間戳被接受、age 0 | 中 | **維持** | 中（不變） | PROVEN |
| TTL-02 遠端切 use_sim_time 關閉 TTL | 中 | **維持（並強化）** | 中（不變） | PROVEN，且我證明不需重啟/重放 |
| TTL-03 TTL 內延遲重排 | 中 | **維持** | 中（不變） | PROVEN（另有獨立重放串佐證） |
| TTL-04 verifier 時鐘跳動 | 中 | **維持**（附範圍澄清） | 中（不變） | PROVEN（libfaketime 模擬） |
| TTL-05 無 TTL 上限 | 低 | **維持** | 低（不變） | PROVEN |
| TTL-06 raw 端延遲不計入 | 低 | **維持** | 低（不變） | PROVEN |
| TTL-07 取樣後停頓不計入 | 低 | **維持**（結構成立，示範為注入） | 低（不變） | 結構 PROVEN；自然發生 NOT PROVEN |
| TTL-08 執行期改 ttl_ms 無效 | 低 | **維持** | 低（不變） | PROVEN |

「已檢查無問題」8 項與 4 項觀察：抽查後**全部維持**，未發現被漏判的弱點。

重跑結果：`boundary` 全數 as-expected；12 個 e2e 情境全部 `REPRODUCED / as predicted`、`exit=0`，耗時約 58 秒。行號 `verifier_node.py:88/90/113/135/138/141/147`、`signer_node.py:33/42/60-64/83`、`replay_window.py:26-31` 與對方引用完全一致。

---

## 逐項

### TTL-01 — 維持（中）
- 行號核對：`verifier_node.py:90` 為 `age_ns = max(0, now_ns - source_stamp_ns)`，`:138` 為 `age_ns > ttl_ms*1e6`。正確。
- 機制確認：未來 `source_stamp` 使 `now-stamp` 為負，`max(0,·)` 歸零，故 age 回報 0、永不過期。`boundary` B7（+1 ns / +60 s / +365 天）皆 OK age_ns=0，重現。
- 質疑前提：純粹觸發此項需 signer 時鐘領先（偏移/NTP 錯誤）或攻擊者能取得未來簽章（即 TTL-02/simsigner）。單靠良性時鐘偏移時，效果是「有效期被靜默延長 D」，且 `VerificationEvent.age_ns=0` 掩蓋異常——這是真實且有安全意義的監控盲點，不只是健壯性問題。
- 替代解釋：無。行為由 `:90` 直接決定。
- 可推翻而未成立：`:90` 前後**沒有**任何對負 age 的拒絕；程式亦無時鐘同步假設的檢查。
- 裁決：維持，嚴重度不變。與 TTL-02 共用同一根因（`:90` 的歸零）——見下。

### TTL-02 — 維持並強化（中）
協調者特別要求查核：無私鑰者切 `use_sim_time` 後舊指令重送是否真的成立、各步驟需要什麼權限。我另寫 `ttl02_probe.py`，從一個**從未載入金鑰**的節點操作，並刻意把「關閉 TTL」與原報告的「重啟+重放」拆開。

- 行號核對：`verifier_node.py:88`、`signer_node.py:83` 皆用 `get_clock()`，兩節點都未限制 `use_sim_time`。正確。
- 各步驟權限（實測）：
  - 讀參數：`ros2 param describe /ros2_pqc_verifier use_sim_time` → `Type: boolean`，無金鑰可讀。
  - 寫參數：`ros2 param set … use_sim_time true` → `Set parameter successful`，無金鑰、執行期生效。預設無 SROS2 存取控制，任何同 domain 節點皆可。
  - 擷取與重送：訂閱/發佈 `/cmd_vel/signed`，皆不需金鑰。
- 強化（我的獨立觀察，`ttl02_probe.py`，PROVEN）：**單獨**切 `use_sim_time=true`、不發 `/clock`、不重啟、不重放，TTL 即完全關閉：
```
A 扣留 3 秒（攻擊前）: seq=0 -> EXPIRED reported_age=3008.4ms forwarded=0
$ ros2 param set /ros2_pqc_verifier use_sim_time true  → Set parameter successful
A 同一筆、同樣老、僅多了 use_sim_time: seq=0 -> OK reported_age=0.0ms forwarded=1
B 全新一筆、扣留 4 秒: seq=1 -> OK reported_age=0.0ms forwarded=1
C 全新即時一筆: seq=2 -> OK reported_age=0.0ms forwarded=1
$ ros2 param set … use_sim_time false
D 還原後扣留 3 秒: seq=3 -> EXPIRED  ← TTL 恢復
```
  機制：sim time 無 `/clock` 時為 0，`now_ns=0`，`age=max(0, 0−stamp)=0`——即 TTL-01 根因被遠端、無金鑰地觸發。改回 `false` 即恢復，證明雙向執行期生效。
- 對原報告框架的修正（非推翻，是釐清）：原 `simparam` 情境把效果放在「重啟後重送 seq=79 較高序號、並推高 replay window 使後續合法訊息 REPLAY」。我確認該連鎖成立（重跑 `simparam` 重現：replay 前 EXPIRED、切 sim_time 後 OK、後續合法 seq=1 → REPLAY）。但**關閉 TTL 這個核心不需要重啟或重放**；重啟只是額外帶來「清掉 replay 狀態以便重送舊高序號」與「replay 污染」的加成影響。原報告已誠實標註「攻擊者能否自行促成重啟：NOT PROVEN」，此結論不受我的修正影響。
- 可推翻而未成立：若專案建議部署下該攻擊者無法呼叫參數服務（例如附 SROS2 policy 並實測 `set_parameters` 被拒）即可推翻——但 repo 目前無此 policy。SROS2 能否擋下：未執行（與原報告一致）。
- 裁決：維持，嚴重度不變。核心影響較原框架更易達成（不需重啟），故若有調整只會往上、不會往下；在「無 DDS 存取控制」的共同前提下維持中。

### TTL-03 — 維持（中）
- 行號核對：`verifier_node.py:138-147`、`replay_window.py:26-31`。正確。
- 重現：對方 `reorder` 與 B14 皆得 `/cmd_vel/verified` 順序 `[0.0, 1.0]`（STOP 後出現較舊 GO）。
- **獨立佐證**：我在「重放與 sequence」討論串（分支 `claude/project-thread-3zbpfh`，F-2）以完全不同的腳本獨立證出相同語意（視窗內亂序照收、依到達順序交付）。兩套獨立測試一致，信心高。
- 質疑前提：需要能扣留/延遲的 on-path 攻擊者；原報告已正確指出「只能發佈/訂閱者通常做不到，因原訊息先占 sequence」。前提陳述準確。
- 裁決：維持。

### TTL-04 — 維持（中），附範圍澄清
- 行號核對：`:88`、`:138-141`。正確。
- 重現：`rollback`（倒退 10 s 使 EXPIRED 訊息復活 → OK）、`forward`（前跳 2 s 使合法訊息 EXPIRED）、B15 皆重現。
- 範圍澄清（非降級）：此項含兩種子情形，安全含意不同——
  - **倒退復活**：真正的安全問題，但需「系統時鐘 step」**且**攻擊者握有一筆未曾送達的訊息，兩個前提。
  - **前跳拒收**：屬**可用性**（fail-closed，較安全的失敗方向），非機密性/完整性破壞；原報告已以「影響可用性」陳述，措辭準確。
- 替代解釋查核：libfaketime 以 `FAKETIME_DONT_FAKE_MONOTONIC=1` 只偽造系統/ROS 時鐘、不動 monotonic，方法合理。原報告誠實標註「真實主機 step 時 `get_clock().now()` 是否跟著變動：未執行」。我亦無法在不影響整個容器的情況下 step 真實主機時鐘，故採同一限制。
- 裁決：維持，嚴重度不變；建議彙整時將「倒退復活（安全）」與「前跳拒收（可用性）」分列。

### TTL-05 — 維持（低）
- 行號核對：`signer_node.py:33,42`、`verifier_node.py:138` 直接用 `msg.ttl_ms`，verifier 無對應上限參數。正確。
- 重現：`ttlmax`、B5/B6（ttl=2^32−1，49 天 OK、50 天 EXPIRED）。最大 ≈ 49.7 天。
- 質疑前提：需受信任 signer 誤設或其設定遭竄改（無金鑰者改不了 ttl，B9 已證）。屬縱深防禦缺口而非直接可被外部利用，低嚴重度適當。
- 裁決：維持。

### TTL-06 — 維持（低）
- 行號核對：`signer_node.py:83-84` 於處理 raw 時才取時間；`Twist` 無時間欄位；raw QoS `:60-64` depth 10。正確。
- 重現：`rawstale`（SIGSTOP 暫停 signer，6 秒前的 raw 指令恢復後 reported_age≈5.5 ms → OK）。
- 本質澄清：`Twist` 本身不帶時戳，系統無從得知 raw 的「發出時刻」，此為設計限制而非實作缺陷；`docs/message_spec_zh.md` 已載明 `source_stamp` 是簽章時間。原報告如此定位，準確。
- 裁決：維持。

### TTL-07 — 維持（低），示範性質澄清
- 行號核對：`:88` 取樣、`:113/:135`、`:147` 發佈，中間不再檢查時間。正確——**結構缺陷（發佈前無第二次 age 檢查）由程式碼即可確認，成立**。
- 示範澄清：B16 以 monkeypatch 讓 `backend.verify` `sleep(2)` 並**手動**把測試時鐘 `v.clk.ns += 2*S`。即該 2 秒的時鐘推進是注入的。真實 verifier 驗章為次毫秒級；原報告已標「自然發生 NOT PROVEN」。
- 裁決：維持。結構成立、嚴重度低、自然發生未證，三者皆與原報告一致，無需修改。

### TTL-08 — 維持（低）
- 行號核對：`signer_node.py:42` 僅建構時讀取，無參數 callback，未宣告 read-only。正確。
- 重現：`ttlparam`（set 50 → `Set parameter successful`、get 顯示 50，但下一筆簽章 `ttl_ms` 仍為 500）。
- 定位：操作者誤以為已縮短 TTL，`ros2 param get` 又顯示新值，屬可觀測性/操作陷阱。低嚴重度適當。
- 裁決：維持。

---

## 抽查「已檢查，未發現問題」

| 項目 | 複查方式 | 結果 |
|---|---|---|
| 邊界 `age==ttl` 接受、+1 ns 拒絕 | B1/B2 重現 + 核對 `:138` 為嚴格 `>` | 維持 |
| `ttl_ms=0` 僅 age=0 接受 | B3/B4 重現 | 維持 |
| 竄改 `source_stamp`/`ttl_ms` → DIGEST_MISMATCH / SIG_INVALID | B8/B9 重現 | 維持 |
| TTL 內重送已接受訊息 → REPLAY | B13 重現 | 維持 |
| 過期訊息不推進 replay window | `:138-141` 檢查順序（TTL 在 replay 前）+ **我在重放串以獨立腳本證出同一結論（P-3）** | 維持，信心高 |
| `ttl_ms=-1/2^32` signer 丟棄不繞回 | B17 重現 | 維持 |
| 負秒 → 不當掉 | B12（INTERNAL_ERROR）重現，**與我重放串 T2 的負 source_stamp 結論一致** | 維持 |

觀察 4 項（header.stamp 未簽、負時戳回 INTERNAL_ERROR 而非專用碼、未正規化 nanosec、2038 溢位）均以程式碼複核，定位準確，無升級必要。

一點補充（不改裁決）：檢查順序為 TTL（`:138`）先於 replay（`:141`），故過期的重放訊息回報 `EXPIRED` 而非 `REPLAY`，會在監控上掩蓋「這其實是一次重放」。原報告於 B13 已呈現此行為，僅此註記。

---

## 我未測的部分（範圍聲明）
- 跨主機、實機、arm64、其他 RMW：未執行。
- 真實 NTP 攻擊或真實主機時鐘 step：未執行（與原報告同，以 libfaketime 代替）；真實主機上 `get_clock().now()` 是否隨 step 變動：未執行。
- SROS2 能否擋下 TTL-02 的參數呼叫：未執行。
- TTL-02 的重啟是否可由攻擊者自行促成：未執行（屬節點重啟狀態討論串）。
- 真實網路上扣留 DDS 封包：未執行（以 topic remap 代替）。
- TTL-07 的停頓是否能自然或被遠端誘發：未執行。

## 檔案
- 本反駁報告：`review/ttl-rebuttal/REBUTTAL.md`
- 獨立探針：`review/ttl-rebuttal/ttl02_probe.py`、`review/ttl-rebuttal/run_probe.sh`
- 對方報告（未改）：`review/ttl-clock/REPORT.md`（分支 `claude/project-thread-rdzm67`）
