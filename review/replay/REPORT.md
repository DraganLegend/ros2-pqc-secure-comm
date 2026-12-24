# 審查報告：重放防護與 sequence

- 範圍：重放視窗的邊界/亂序/重複/跳號/序號極值與溢位；序號與 signer 身分、topic、金鑰的綁定；用合法或偽造訊息推高視窗造成拒絕服務；狀態更新是否發生在驗章之前。
- 不在本串範圍：signer/verifier 重啟後的狀態（另一討論串），遇到時只註明交界。
- 方法：在 `review/env` 的審查映像內，啟動**真實**的 `signer_node` 與 `verifier_node`，並直接測試產品 `ReplayWindow`。所有簽章都用產品的 `TwistAdapter` + `OqsMlDsa44Backend` 產生，偽造訊息則刻意帶錯簽章。
- 重現：見本目錄 `README.md`。一次完整執行約 80 秒。
- 證據分級：PROVEN＝本環境實際觀察到；NOT PROVEN＝合理但本環境未能穩定重現；未執行＝未測。
- 待確認（版本）：liboqs-python 0.17.1-dev 搭 liboqs 0.14.0 有版本不一致警告；本報告只依賴 sign/verify 的布林結果與產品純 Python 邏輯，不依賴其他 oqs API。

量測主機：審查映像（ROS 2 Humble/jammy 容器），單機、同容器內節點。commit 見交付欄。

---

## 摘要

| 編號 | 發現 | 嚴重度 | 狀態 |
|---|---|---|---|
| F-1 | 跨 verifier 行程重放：同一 `SignedTwist` 可被重放到另一個 verifier（重放狀態只存在單一行程記憶體） | 中 | PROVEN |
| F-2 | 視窗內亂序照單全收，並依**到達順序**交付 `/cmd_vel/verified`，無序號單調性保證（舊 go 可排在新 stop 之後） | 中 | PROVEN（verifier 語意）／端到端 NOT PROVEN |
| F-3 | 對 `/cmd_vel/signed` 灌入「digest 正確、簽章錯誤」訊息，強迫每筆做 ML-DSA-44 驗章，排擠合法命令 | 中（威脅模型列為 non-goal） | PROVEN（合法命令遺失）／長時間 CPU 飽和 NOT PROVEN |
| F-4 | `ReplayWindow` 每接受一筆就 O(W) 重建 `accepted_sequences`；大視窗成本高（W=65536 約 2.5 ms/筆） | 低（預設 W=64 不受影響） | PROVEN |
| F-5 | signer 序號達 2^64 時 `struct.pack('<Q')` 失敗，之後永久丟棄所有訊息（無回繞/無告警升級） | 資訊性（2^64 實務不可達） | PROVEN |

### 已檢查且未發現問題（正面結果）
- P-1 `ReplayWindow` 邏輯對 320,000 次隨機輸入與獨立參考模型**完全一致**（含 W=1/2/3/64、極值附近）。
- P-2 視窗記憶體有界：10 萬筆遞增後 `accepted_sequences` 恆為 64，不會因跳號或極值暴脹。
- P-3 狀態更新發生在**驗章與 TTL 之後**（`verifier_node.py:135`→`138`→`141`）：偽造/過期/未受信任的高序號訊息**不會**推高視窗。
- P-4 序號、`source_id`、`key_id`、`topic_name` 全綁進 canonical bytes：改任一項而不重簽→`DIGEST_MISMATCH`；重算 digest 但無私鑰→`SIG_INVALID`（即使換成同一把公鑰的別名身分）。
- P-5 重放狀態以 `(source_id, key_id)` 隔離，彼此不互相汙染。
- P-6 僅改未簽章欄位（ROS `header`）重送仍被判 `REPLAY`（綁定不依賴 header）。

---

## F-1　跨 verifier 行程重放（中，PROVEN）

**位置**：`src/ros2_pqc_crypto/ros2_pqc_crypto/replay_window.py:18`（`self._states` 為實例屬性）、`src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py:52`（每個 verifier 各自 `ReplayWindow`）。

**前提**：攻擊者能擷取匯流排上的一筆合法 `SignedTwist`，且目標 verifier 在同一把金鑰下受信任、`topic_name` 參數相同、訊息仍在 TTL 內。多機隊共用同一金鑰時尤其成立。

**影響**：重放防護只在**單一 verifier 行程內**有效。對 robot A 送過一次的命令，原封重放到 robot B 的 verifier 會被接受並發佈 `/cmd_vel/verified`。序號空間沒有 verifier/收件者身分，canonical bytes 綁的是 signer 端的 `topic_name` 參數而非實際 DDS topic。

**證據**（T4，`t4_scope.py`）：
```
AS-EXPECTED | 同一筆重放到 robot A | got=REPLAY
AS-EXPECTED | 同一筆重放到 robot B（topic 已 remap，topic_name 參數仍為預設） | got=OK
AS-EXPECTED | TTL 後 SignedTwist 重放到 robot A | got=EXPIRED
```

**重現**：`ROS_DOMAIN_ID=54 python3 review/replay/t4_scope.py`（容器內，已建置並 source）。

**什麼證據能推翻**：若產品在 canonical bytes 中加入收件者/verifier 身分或 nonce，或 verifier 間共享重放狀態，則 B 應回 `REPLAY`/`SIG_INVALID`。若部署規定每台 verifier 使用不同金鑰或不同 `topic_name`，則此路徑在該部署下不成立——這是部署假設問題，請反駁串確認 repo 是否宣稱單鑰多機。

**交界**：TTL 的時鐘假設由「TTL 與時鐘」討論串負責；此處只用到「TTL 內」這個前提。

---

## F-2　視窗內亂序照收、依到達順序交付（中；verifier 語意 PROVEN，端到端 NOT PROVEN）

**位置**：`replay_window.py:20-39`（只做去重與「新於 hi−W」判定，不要求單調遞增）；`verifier_node.py:144-147`（通過即立刻 publish，順序即到達順序）。

**前提**：攻擊者或不穩定網路能在 TTL 與視窗範圍內延遲/重排 `/cmd_vel/signed`。

**影響**：`ReplayWindow` 只保證「不重複、不過舊」，**不保證交付順序等於序號順序**。較舊但仍在視窗/TTL 內的「go」若晚於較新的「stop」到達，兩者都會被接受，且 `stop→go` 依到達順序送到 `/cmd_vel/verified`，使機器人最後看到的是舊命令。預設 `ttl_ms=500`、`replay_window_size=64` 把可利用區間限制在 500 ms / 64 序號內。

**證據**：
- verifier 語意（T2-C，`t2_verifier_live.py`，PROVEN）：
```
AS-EXPECTED | stop seq=163 | got=OK
AS-EXPECTED | go seq=100（落後 63） | got=OK
（/cmd_vel/verified 依到達順序出現 stop 後再出現 go）
AS-EXPECTED | seq=99（落後 64） | got=REPLAY   ← 超出視窗才擋
```
- 端到端主動攻擊（T5，`t5_reorder_attack.py` + `attacker.py`，NOT PROVEN）：在真實 signer/operator 下，攻擊者攔到 stop 後補送舊 go，25 次嘗試中**沒有**穩定造成「stop 後接 go」的反轉；flood 版本反而多半造成命令遺失（下方 F-3）。乾淨的順序反轉本環境未達成。
```
attacker=none    trials=25 {'inverted': 0, 'stop_last': 25, ...}
attacker=flood   trials=25 {'inverted': 0, 'stop_last': 2, 'stop_lost_go_last': 2, 'none': 21}
```

**重現**：`t2_verifier_live.py`（語意）、`t5_reorder_attack.py`（端到端）。

**什麼證據能推翻**：若 verifier 改為要求嚴格遞增（拒絕任何 `sequence < highest`），或以序號而非到達順序排序輸出，則 T2-C 的第二筆 go 應被拒。若能在端到端穩定重現「stop 後交付 go」（例如用可精準控制到達順序的網路夾層），則 F-2 應升為 PROVEN；反駁串可用更精確的時序注入嘗試推高或推翻此端到端結論。

---

## F-3　以「正確 digest、錯誤簽章」訊息強迫驗章造成排擠（中；威脅模型列 non-goal）

**位置**：`verifier_node.py:132`（digest 比對，便宜，先擋掉亂數）→ `verifier_node.py:135`（ML-DSA-44 驗章，昂貴）。`/cmd_vel/signed` 無任何上游准入控制，任何 DDS 參與者都可發佈。

**前提**：攻擊者在 DDS 圖上能發佈 `/cmd_vel/signed`。digest 由公開的 canonical 規則算出，不需要私鑰即可做出「digest 正確但簽章錯誤」的訊息，繞過便宜的 digest 關卡、直達昂貴的驗章。

**影響**：每筆這種訊息都強迫 verifier 執行一次完整 ML-DSA-44 驗章。本環境下的灌送使合法 go/stop 多半無法送達（25 次中 21 次兩者皆未送達）。威脅模型 `docs/threat_model_zh.md:49-59` 明確把 DoS 列為 non-goal，故此為「確認 non-goal 的實際後果」，非違反既定保證。

**證據**（T5 flood）：見 F-2 的 `none=21/25`。注意：log 末端 `attacker.py` 的 `KeyboardInterrupt` traceback 是清理時 SIGINT 攻擊者行程所致，非產品錯誤。

**與重放狀態的關係（正面）**：因驗章在前、視窗更新在後（P-3），此類灌送**不會**汙染或推高重放視窗——flood 停止後合法命令的序號判定不受影響。

**什麼證據能推翻**：若 verifier 在驗章前加入來源准入/速率限制，或 digest 關卡之外先用更便宜的檢查過濾，則灌送不應造成合法命令遺失。長時間（分鐘級）CPU 飽和曲線本環境未量測（NOT PROVEN），反駁串可補。

---

## F-4　`accepted_sequences` 每次接受 O(W) 重建（低）

**位置**：`replay_window.py:35-38`（每接受一筆即以集合包含式重建整個 `accepted_sequences`）。

**影響**：單筆 `check_and_update` 成本隨 `window_size` 線性成長。預設 W=64 無感；大視窗明顯：

**證據**（T1，`t1_window_unit.py`，滿載視窗）：
```
W=64    約 3.1 us/筆
W=4096  約 169 us/筆
W=65536 約 2497 us/筆（2.5 ms）
```
記憶體仍有界（P-2）。此項與「延遲量測」討論串相關，列為交界。

**什麼證據能推翻**：改用環形 bitmap（O(1) 判定與滑動）即可消除此成本；若產品宣稱大視窗場景，應量測其對 p99 延遲的貢獻。

---

## F-5　signer 序號 2^64 溢位後永久停擺（資訊性）

**位置**：`signer_node.py:46`（`self._sequence = 0`，Python int 無上限）、`:103`（`signed_msg.sequence = self._sequence`）、`:113`（`+= 1`）；溢位點在 `twist_adapter.py:45` 的 `struct.pack('<Q', sequence)`（`SignedTwist.sequence` 為 uint64）。

**影響**：`_sequence` 達 2^64 時 pack 丟 `argument out of range`，被 `:114-115` 的 try 捕捉並**靜默丟棄**該筆（只記一行 error，不升級、不回繞、不重置）。此後每一筆都在同一點失敗，signer 永久不再發出任何訊息。2^64 ≈ 1.8×10^19，以 20 Hz 計約需 2.9×10^10 年，實務不可達；列為資訊性。

**證據**（T3，`t3_signer_overflow.py`，把起始 `_sequence` 設到 2^64−2，其餘不動）：
```
送 5 筆 raw，實際簽出的序號 | got=[2^64-2, 2^64-1]
[ERROR] ros2_pqc_signer: Signing failed, dropping message: argument out of range  ×3
signer 內部 _sequence 停在 2^64
```

**什麼證據能推翻**：此為不可達邊界；若產品加入回繞語意（配合 F-1/F-2 的綁定重設），行為會改變。無安全急迫性。

---

## 交界與未執行

- signer/verifier **重啟後**的序號與視窗狀態：另一討論串負責。觀察到視窗為行程內記憶體（`replay_window.py:18`），重啟即歸零——重啟後舊序號可被重新接受，這會放大 F-1/F-2，請該串接手量化。
- TTL 的時鐘來源與偏移：由「TTL 與時鐘」討論串負責；F-1/F-2 只用「TTL 內」為前提。
- benchmark 缺號/offset（T6）：`csv_rows=40/40 offset=0`（正常結束）vs 未自行結束時 `缺=[0,1,2,3]`、`offset=2`，屬「延遲量測」討論串。此處只確認 bench 序號在正常結束時與 signer 序號對齊（offset 0）。
- 跨主機/實機、arm64：未執行。
- 長時間 CPU 飽和曲線（F-3）、精準時序注入的端到端順序反轉（F-2）：未執行/未穩定重現。

## 檔案
- 報告：`review/replay/REPORT.md`
- 重現腳本：`review/replay/`（`common.py` `setup_keys.py` `t1_window_unit.py` `t2_verifier_live.py` `t3_signer_overflow.py` `t4_scope.py` `t5_reorder_attack.py` `attacker.py` `t6_bench_shift.py` `in_container.sh` `run.sh` `README.md`）
