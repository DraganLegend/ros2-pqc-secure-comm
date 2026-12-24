# 交叉反駁報告：重放與 sequence

對「重放與 sequence」審查報告（分支 `claude/project-thread-3zbpfh`，commit `f6f7c49`，`review/replay/REPORT.md`）的獨立反駁。我沒有修改對方的報告或腳本，也不彙整其他項目。

- **立場**：盡量推翻每一項，不是替它背書。無法推翻不代表保證正確，只代表在本環境、本方法下沒找到反例。
- **方法**：
  1. 先完整重跑對方腳本（`review/replay/run.sh`），確認其結果可重現。
  2. 再用**自己寫的**腳本（本目錄 `m_*.py`），以不同做法檢驗，特別針對機制與前提，而非只改參數重跑。
- **環境**：與對方相同的審查映像 `ros2-pqc-review:humble`（ROS 2 Humble/jammy、Fast DDS 2.6.12、liboqs 0.14.0），單機、同容器內節點、x86_64。
- **證據分級**：PROVEN＝本環境實際觀察到；NOT PROVEN＝合理但本環境未穩定重現；未執行＝未測。
- **重現**：本目錄 `run.sh`（約 90 秒）。輸出存於 [results-2026-12-23.txt](results-2026-12-23.txt)，以下引用皆出自該檔或對方 `run.sh` 的重跑。

## 裁決總表

| 編號 | 對方發現 | 原嚴重度 | 裁決 | 證據 |
|---|---|---|---|---|
| F-1 | 跨 verifier 行程重放 | 中 | **維持（技術事實）**，建議在報告中標明前提非出貨/文件組態 | PROVEN |
| F-2 | 視窗內亂序、依到達順序交付 | 中 | **維持並補強**：端到端在「可重排 MITM」下 PROVEN；在威脅模型所列攻擊者下不可能 | 見內文 |
| F-3 | 灌送強迫驗章、排擠合法命令 | 中（non-goal） | **維持結論、修正機制**：便宜灌送（不觸發驗章）同樣嚴重，故非「驗章」專屬 | PROVEN |
| F-4 | `accepted_sequences` 每次 O(W) 重建 | 低 | **維持** | PROVEN |
| F-5 | 序號 2^64 溢位後永久停擺 | 資訊性 | **維持** | PROVEN |
| P-1…P-6 | 正面結論（無問題） | — | **抽查後維持**（P-3 以不同方法獨立複查） | PROVEN |

沒有任何一項被推翻。兩項有實質修正：F-3 的機制敘述、F-1 的前提定位；F-2 補強為更精確的雙向結論。

---

## F-1　跨 verifier 行程重放 — 維持（技術事實），修正前提定位

**重跑對方 T4**（`review/replay/run.sh`）：`同一筆重放到 robot B … got=OK`，與對方一致。

**獨立複查**（`m_f1.py`，做法與對方不同：三個 verifier A/B/C，額外加入「topic_name 參數不同」的 C 作為對方自列的推翻條件）：
```
A 接受原始訊息 | got=OK
同一筆重放回 A（同一行程，視窗記得） | got=REPLAY
同一筆重放到 B（別的 verifier 行程，同金鑰同 topic_name） | got=OK
同一筆送到 C（topic_name 參數不同）→ 推翻條件 | got=DIGEST_MISMATCH
```

**判讀**：
- 技術根因成立且 PROVEN：canonical bytes（`twist_adapter.py:38-54`）只綁 `source_id`、`key_id`、signer 端 `topic_name` 參數，**沒有收件者/verifier 身分**，`replay_window.py:18` 的狀態又是行程內記憶體。故同金鑰、同 `topic_name` 參數的另一 verifier 會接受。**維持**。
- 對「部署前提是否合理」的評估：對方前提是「多機隊共用同一金鑰、同一 DDS 圖、相同 `topic_name`」。檢查 repo（`README_zh.md`、`docs/*_zh.md`、`trust_store.yaml`）：出貨組態是**單 signer、單 verifier、單一金鑰、單一 source_id** 的 MVP，文件沒有描述多機隊，也沒有單鑰多機的建議。威脅模型（`docs/threat_model_zh.md`）沒有宣稱保護多收件者。因此此路徑只在一個**未出貨、未記載**的部署下成立。
- **建議**：嚴重度維持「中」可接受，但應在發現中標明「前提為假想的單鑰多機部署，非 repo 出貨或文件所述組態」；對出貨 MVP 本身，實際影響接近資訊性。C 的結果證實對方自列的推翻條件有效：**每台 verifier 使用不同 `topic_name` 參數即可阻斷此路徑**（得到 `DIGEST_MISMATCH`）。
- **我未能推翻**技術事實本身。

---

## F-2　亂序照收、依到達順序交付 — 維持並補強（雙向更精確）

**重跑對方 T2-C**（verifier 語意）：`stop seq=163 OK`→`go seq=100 OK`→`/cmd_vel/verified 順序 [0.0, 1.0]`→`seq=99 REPLAY`，與對方一致。verifier 語意 PROVEN 無誤。

對方把端到端標為 NOT PROVEN（25 次 0 反轉）。我用兩種攻擊者各跑 20 輪，把「端到端」拆成兩個明確問題（`m_f2.py` + `m_replay.py` + `m_shim.py`）：

```
MODE=replay trials=20 {'inverted(最後是go)': 0, 'stop_last(最後是stop)': 20, ...}
MODE=mitm   trials=20 {'inverted(最後是go)': 20, 'stop_last(最後是stop)': 0, ...}
```

- **威脅模型所列攻擊者（只訂閱/發佈、重放已擷取的 go）：0/20 反轉。** 原因：operator 的 go 已先經 verifier 接受並交付，攻擊者重放同一筆時序號已在視窗內 → `REPLAY`，機器人最後看到的仍是 stop。這解釋了對方端到端跑不出來的根本原因，也表示在威脅模型 `docs/threat_model_zh.md:17-23`（「重送舊的 signed command」＝只能重放，不能攔截/延遲）下，乾淨反轉**不可能**。
- **可重排的 MITM（夾在 signer 與 verifier 之間，扣住 go、先放 stop、30 ms 後放 go，不持私鑰、不改內容）：20/20 反轉。** 這證明只要攻擊者具備**延遲/重排**能力，端到端反轉可穩定重現（比對方的 NOT PROVEN 更強的結論）。

**裁決：維持**，並補強端到端結論：
- 在威脅模型所列攻擊者下：端到端反轉不可能（PROVEN 不可行）。對方標 NOT PROVEN 偏保守，實際是「做不到」。
- 在具重排能力的 MITM（超出威脅模型所列能力）下：端到端反轉 PROVEN。
- 真正不需攻擊者的觸發情境是**良性網路亂序**；但 repo 用 RELIABLE QoS，在單一 DDS 圖上會修復順序，故良性亂序在出貨組態不易發生。嚴重度「中」對 verifier 語意（缺單調性）而言可接受，但應註明：可利用性取決於攻擊者是否能重排，而非僅能重放。

---

## F-3　灌送排擠合法命令 — 維持結論，修正機制

對方敘述：攻擊者用「digest 正確、簽章錯誤」訊息**繞過便宜的 digest 關卡、直達昂貴的 ML-DSA-44 驗章**，每筆強迫一次驗章以排擠合法命令。

**關鍵反駁測試**（`m_f3.py` + `m_flood.py`）：對照三種灌送，其中「便宜」版本用**錯誤 digest**，會在 `verifier_node.py:132` 的 digest 比對就被擋下，**完全不會進入 `:135` 的驗章**。送 60 筆合法 go/stop，送完後再等 5 秒長尾，統計「曾經送達」與「真正未達」。10 Hz：

| 灌送 | 曾送達/60 | 真正未達 | SIG_INVALID（進入驗章）事件 |
|---|---|---|---|
| 無 | 60/60 | 0 | 0 |
| **便宜（錯 digest，不觸發驗章）** | **0/60** | 60 | 0 |
| 昂貴（digest 對、簽章錯，強迫驗章） | 2/60 | 58 | 14484 |

30 Hz 下同樣接近（昂貴 15/60、便宜 12/60）。

**判讀**：
- 對方的結論「灌送會排擠合法命令、造成遺失」**成立且 PROVEN，維持**。威脅模型把 DoS 列為 non-goal（`:49-59`）也正確，嚴重度「中（non-goal）」不變。
- 但機制敘述**須修正**：一個**完全不觸發簽章驗章**的便宜灌送（錯 digest）同樣（甚至更）嚴重（本次 0/60）。因此排擠的主因**不是**「強迫 ML-DSA-44 驗章」這條昂貴路徑，而是：單執行緒 verifier（`verifier_node.py` 無多執行緒 executor）＋ 訂閱佇列 `secure_qos` 僅 **KEEP_LAST depth=10**（`verifier_node.py:62-66`）＋ `/cmd_vel/signed` 無任何上游准入控制，面對任何高速灌送都會把合法訊息擠掉或拖過 TTL。「攻擊者繞過便宜關卡直達昂貴驗章」的框架誇大了簽章驗章的角色。
- **基準對照**（無灌送 60/60、p50≈5 ms）排除了「測試容器負載／測試寫法」作為遺失主因：沒有攻擊者時本測試收送完全正常。
- **未執行**：以修改 QoS 深度或改多執行緒 executor 來分離「佇列深度」與「CPU 飽和」各自的貢獻（不可改產品程式碼，故未做）；分鐘級 CPU 飽和曲線也未測。

---

## F-4　`accepted_sequences` 每次 O(W) 重建 — 維持

重跑對方 T1：`W=64 約 3.0 us`、`W=4096 約 107.7 us`、`W=65536 約 1910.8 us`，線性成長明確，與 `replay_window.py:35-38` 每次以集合包含式重建一致。預設 W=64 無感。**維持（低）**。此項與延遲串相關，屬交界。

## F-5　序號 2^64 溢位後永久停擺 — 維持

重跑對方 T3：起始 `_sequence` 設到 2^64−2 後，簽出 `[2^64-2, 2^64-1]`，其後 `argument out of range` 連續丟棄，`_sequence` 停在 2^64。溢位點在 `twist_adapter.py:45` 的 `struct.pack('<Q', sequence)`（uint64）。2^64 以 20 Hz 約需 2.9×10^10 年，實務不可達。**維持（資訊性）**。

---

## 抽查「已檢查無問題」（正面結論）

- **P-1 / P-2**（視窗邏輯對 320,000 次隨機輸入與參考模型一致；10 萬筆後 `accepted_sequences` 恆為 64）：重跑 T1 皆 `unexpected=0`、`大小=64`。**維持**。
- **P-3**（狀態更新晚於驗章/TTL，無效高序號不推高視窗）：這是最關鍵的安全性質，我用**不同於對方的方法**獨立複查（`m_p3.py`：連送四種無效理由的高序號，再確認遠低於它的合法序號仍 OK、且那些高序號本身之後仍能被合法接受）：
```
偽造簽章 高序號 SIG_INVALID / 錯 digest DIGEST_MISMATCH / 過期 EXPIRED / 未受信任 key KEY_NOT_TRUSTED
合法 低序號 1000 仍被接受（視窗未被推高） OK
先前偽造過的高序號改用合法簽章仍可被接受 OK
```
全數 AS-EXPECTED。**維持**。狀態更新確實發生在 `verifier_node.py:135`（驗章）→`138`（TTL）→`141`（視窗）之後。
- **P-4 / P-5 / P-6**（序號、`source_id`、`key_id`、`topic_name` 綁入 canonical；`(source_id, key_id)` 隔離；只改未簽 header 仍 REPLAY）：重跑 T2 全數 AS-EXPECTED，另 `m_f1.py` 的 C 案例再次佐證 `topic_name` 綁定。**維持**。

## 我也未能推翻／未執行

- F-1 的技術根因、F-2 的 verifier 語意、F-3 的「會造成遺失」、所有正面結論，我都未能推翻。
- 未執行：跨主機/實機、arm64、其他 RMW（如 Cyclone DDS）、SROS2 啟用下的行為、分鐘級 CPU 飽和曲線、以改 QoS 深度分離 F-3 的佇列 vs CPU 貢獻（受「不改產品程式碼」限制）。
- 交界同意對方劃分：重啟後狀態、TTL 時鐘來源分屬其他討論串。

## 檔案

- 報告：`review/replay-rebuttal/REPORT.md`
- 輸出：`review/replay-rebuttal/results-2026-12-23.txt`
- 腳本：`reb_common.py`（精簡自對方 common.py，使本目錄獨立可跑）、`m_f1.py`、`m_f2.py`＋`m_replay.py`＋`m_shim.py`、`m_f3.py`＋`m_flood.py`、`m_p3.py`、`setup_keys.py`、`in_container.sh`、`run.sh`
