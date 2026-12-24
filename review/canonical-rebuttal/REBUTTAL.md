# 交叉反駁報告：canonical binary 編碼審查

- 日期：2026-12-23
- 反駁對象：分支 `claude/project-thread-h9snv0`、commit `3a696e5`、`review/canonical/REPORT.md`（CB-01～CB-08）。**未修改對方報告。**
- 本反駁：分支 `claude/project-thread-ohsdyt`，目錄 `review/canonical-rebuttal/`。
- 產品基準 commit `b15ff2d`（未修改）。環境沿用 `review/env/`，`rmw_fastrtps_cpp`、liboqs 0.14.0、liboqs-python 0.17.1-dev。
- 方法：不只重跑原腳本。(1) 核對每項引用的檔案行號；(2) 以**獨立自寫**的 spec 編碼器與手寫 CDR（`rebut.py`，不匯入產品 `TwistAdapter`）對未修改的 `verifier_node`/`signer_node` 子程序測試；(3) 對每項質疑前提、嘗試升級或尋找反例；(4) 另以獨立容器、獨立 ROS_DOMAIN_ID 重跑對方關鍵腳本（t2、t4、t5）作確認性交叉比對。
- 重現：`review/canonical-rebuttal/run.sh`（主機執行，需先有 `ros2-pqc-review:humble` 映像；約 50 秒）。測試金鑰於容器內執行時產生，未 commit。
- 標記定義：**PROVEN** 有實際輸出；**NOT PROVEN** 已嘗試但無足夠證據；**未執行** 未嘗試（我方）。「維持／修正／推翻」是對該項發現的裁決。

## 裁決總表

| 編號 | 原嚴重度 | 裁決 | 標記 | 一句話 |
|---|---|---|---|---|
| CB-01 | 中（有前提） | **維持**（嚴重度維持；補充情境與根因） | PROVEN | remap、namespace、預設絕對 topic_name 三種部署皆可跨機器人轉送；根因是共用金鑰，per-key 或 per-robot topic_name 可完全緩解 |
| CB-02 | 低至中 | **維持**（補足下游證據） | PROVEN；真實控制器反應未執行 | NaN/Inf/-Inf 經完整節點路徑並抵達**真實** `verified_cmd_echo` 訂閱者 |
| CB-03 | 低 | **維持**（升級嘗試失敗） | 別名 PROVEN；升級 NOT PROVEN | 時間別名與 NUL 截斷被接受但不改命令/age；嘗試延長 TTL 被 `DIGEST_MISMATCH` 擋下 |
| CB-04 | 低 | **維持** | PROVEN | `header` 不在 canonical，改 stamp/frame_id 仍 OK |
| CB-05 | 資訊 | **維持** | 程式碼事實 PROVEN；跨協定重用 NOT PROVEN | 簽裸 digest、無 ML-DSA context；但 sig/hash_scheme 其餘 255 值全拒，無降級 |
| CB-06 | 低 | **維持** | (a) PROVEN；(b) 未獨立重跑 | 負 `source_stamp` → `INTERNAL_ERROR` 而非規格的 `SCHEMA_ERROR` |
| CB-07 | 低 | **維持** | PROVEN | 4 MiB `source_id` 與 ANSI/換行原樣反射進 `reason` 與 `event.source_id` |
| CB-08 | 資訊 | **維持** | PROVEN | 16 種編碼突變中 14 種既有測試抓不到（14/16 重現） |

**結論：沒有任何一項被推翻。** 對方「在本次範圍內找不到不持私鑰即可改變已簽章命令的方法」的核心結論，經獨立測試後**維持**。以下逐項說明，並列出未能獨立涵蓋的範圍。

---

## 行號核對

逐一比對對方引用的行號與 `b15ff2d` 原始碼，全部正確：
- CB-01 `signer_node.py:34,43,65-67,87`、`verifier_node.py:41,46,75,124`：`topic_name` 參數宣告/讀取、訂閱、以及 `build_canonical_bytes(topic_name=self._topic_name)`。皆相符。另確認 `verifier_node.py:75` 的 `/cmd_vel/signed` 訂閱為**硬編碼**，不可由參數改，與 CB-01 論點一致。
- CB-02 `twist_adapter.py:47-52`（六個 `struct.pack('<d', ...)`，無 `isfinite`）、`verifier_node.py:145-147`（`RESULT_OK`→`publish(msg.command)`）。相符。
- CB-03 `verifier_node.py:89`（`sec*1e9+nanosec`，無 `nanosec<1e9` 檢查）。相符。
- CB-04 `SignedTwist.msg:1`（`header`）、`twist_adapter.py:38-53`（未納入 header）、`signer_node.py:98`（填 `header.stamp`）。相符。
- CB-05 `twist_adapter.py:38-43`、`signer_node.py:94-95`（`sha256(canonical).digest()` 後直接 `sign`）、`oqs_backend.py:27-33`（`sign(digest)`，無 context 參數）。相符。
- CB-06 `verifier_node.py:89,122,148-150`。相符。
- CB-07 `verifier_node.py:102,120,158-160`（`reason`/`event.source_id` 無長度限制）。相符。

---

## 逐項反駁

### CB-01　簽章不綁定實際 topic 或接收者 — 維持（中，有前提）

**獨立測試**（`tests.py c_cb01`，各情境獨立 domain）：一個 `robot_a` signer + 兩個 verifier（`robot_a`、`robot_b`，共用同一 demo 金鑰），攻擊者把 `robot_a` 的 `/cmd_vel/signed` 原封轉到 `robot_b`：

```
維持  CB-01 [remap]      轉送到 robot_b: OK linear.x=1.25（remap 不改 topic_name 參數）
維持  CB-01 [ns_default] 轉送到 robot_b: OK linear.x=1.25（namespace + 預設絕對 topic_name）
維持  CB-01 [perkey]     轉送到 robot_b: DIGEST_MISMATCH（各自不同 topic_name 參數 → 緩解生效）
```

確認性重跑對方 `t4_binding.py`（獨立容器）亦得 remap `OK`、namespace `OK`、param `DIGEST_MISMATCH`，與原報告一致。

**對前提與嚴重度的評估**：
- 原報告列三個前提（共用 `(source_id, key_id)`、未以參數分流 topic、攻擊者可在 TTL 內轉送且 sequence 未用過）。這些前提**成立**，測試已證。
- **補充情境**：我另測「namespace 但 `topic_name` 留預設絕對值 `/cmd_vel/raw`」——此時 signer 實際訂閱全域 `/cmd_vel/raw`（絕對名稱不受 namespace 影響），canonical 字串仍為 `/cmd_vel/raw`，跨機器人同樣可驗。這是比原報告的「relative topic_name」更常見的誤配（操作者用 namespace 分流卻忘了 topic_name 是絕對預設），擴大了 CB-01 的適用面。
- **根因與嚴重度**：真正的根因是**兩台機器人共用同一把金鑰**。只要採 per-robot 金鑰（不同 `source_id`/`key_id`），或對每台設不同 `topic_name` 參數（`perkey` 已證會拒絕），CB-01 即不成立。因此嚴重度「中（有前提）」我**維持**：在共用 demo 金鑰這個實務上很可能發生的誤配下屬中度，但若部署採 per-robot 金鑰則降為非問題。此項與 trust store 審查的「金鑰範圍」議題重疊，建議彙整時交叉參照。
- **是否過高（協調者提問1）**：不過高。理由：remap/namespace 是 ROS 2 多機器人的標準做法，兩者皆**不**改變被簽的 `topic_name` 字串；簽章給人「已對該機器人認證」的錯覺正是風險所在。維持中度並附明確緩解即可，不需上調也不宜下調。

**嘗試推翻但失敗**：找不到「remap/namespace 下 robot_b 會拒絕」的情況（三種部署的轉送皆被接受，唯有顯式 per-robot `topic_name` 才拒絕）。文件（`message_spec`/`architecture`/`threat_model`）亦未明示「一把 key 只能對應一台接收者」或「必須用參數而非 remap」，故原報告所列「可推翻的證據」不存在。

### CB-02　NaN / Infinity 被簽章並轉發 — 維持（低至中），補足下游證據

**獨立測試**（`tests.py c_cb02_downstream`）：啟動未修改的 `signer_node` + `verifier_node` + **真實** `verified_cmd_echo`，對 `/cmd_vel/raw` 發 NaN、Inf、-Inf：

```
維持  CB-02 NaN/Inf 抵達真實下游 verified_cmd_echo
      echo 收到 linear.x 值=['nan', 'inf', '-inf']
```

這補足了原報告標為「下游影響未執行」的一段：非有限值不只通過驗章，還確實抵達一個**真正的 ROS 訂閱者**並被當作已驗證命令印出。全路徑無 `isfinite`。確認性重跑 `t4`（nan/inf 輸出 `linear.x=nan/inf`）與 `t2` C 段（nan/inf/-inf/-0.0/次正規/極大值皆 `OK` 並發佈）一致。

**評估**：維持「低至中」。如原報告所述，能發 raw 的人本就能送任意有限速度，故這不增加偽造能力，屬強健性問題；但「標示為已驗證的 NaN 進入下游」在無防護的控制器上可能造成未定義行為。**真實控制器對 NaN 的反應仍為未執行**（repo 無此類節點）。原報告「可推翻的證據」（規格明示數值合法性由下游負責）不存在——兩份規格與威脅模型皆未提 NaN。

### CB-03　同一簽章可對應多種 wire 表示 — 維持（低），升級嘗試失敗

**獨立測試**（`tests.py c_cb03`）：

```
維持        CB-03 基準                              OK source_stamp_ns=1798022927894329469
維持        CB-03 (sec-3,nsec+3e9) 別名被接受        OK 同source_stamp_ns=True age_ns=1689118
（升級嘗試） CB-03 改 nsec 延長壽命但不重簽          DIGEST_MISMATCH（被拒）
維持        CB-03 source 附加 NUL+evil 被接受        OK event.source_id='demo_source'
```

**協調者提問2（能否升級為改命令/重複執行/延長 TTL）：不能，已實測。**
- 時間別名之所以被接受，正因為 `(sec, nanosec)` 的多種組合算出**相同**的 `source_stamp_ns`，而 digest 綁定的是這個值；因此 `age_ns` 與命令不變，無法延長 TTL。
- 我進一步嘗試把 `nanosec` 改成會**改變** `source_stamp_ns` 的真實值（+400 ms）以延長壽命——結果 `DIGEST_MISMATCH`（verifier 以新值重算 canonical，digest 不符），簽章立刻失效。**升級失敗，NOT PROVEN。**
- NUL 截斷（`demo_source\x00evil`）被接受但 `event.source_id` 仍是 `demo_source`（rclpy 以 `strlen` 截斷），身分不變；sequence 相同仍受 replay window 約束。確認性重跑 `t2` B 段，schema/source/key 的 NUL 附加與 `sec-1/-2/-3` 別名全部重現。

維持低度。真正風險仍是「不同語言的實作看到不同 wire bytes」（例如以原始 bytes 記錄/去重/比身分的 C++ 元件），此為**未執行**（repo 無 C++ 訂閱端）。

### CB-04　`header` 未被簽章涵蓋 — 維持（低）

**獨立測試**（`tests.py c_misc`）：`header.stamp` 改 0、`header.frame_id` 改 `forged_frame`，驗章 `OK published=True`。確認性重跑 `t2` A 段一致。產品內無元件讀 `SignedTwist.header`，`/cmd_vel/verified` 是不含 header 的 `Twist`，故目前無直接後果；`message_spec_zh.md:34-47` 未列 `header` 亦未聲明其未受保護。維持低度（風險在日後誤信）。

### CB-05　沒有獨立 domain separation — 維持（資訊）

程式碼事實 PROVEN：`oqs_backend.py` 的 `sign(digest)`／`verify` 不帶 ML-DSA context，簽的是裸 32-byte SHA-256；`sig_scheme`/`hash_scheme` 不在 canonical 內。但「目前不可利用」亦成立：`t2` A 段實測 `sig_scheme`/`hash_scheme` 其餘各 255 個值**全部被拒**（未被拒數量 = 0），無演算法降級。跨協定金鑰重用為 NOT PROVEN（前提是同把私鑰另替他系統簽任意 32-byte 值，repo 無此用法）。維持資訊等級，建議在加入第二種演算法或訊息型別前處理。

### CB-06　部分畸形輸入回報不符規格 — 維持（低）

- (a) **獨立 PROVEN**（`c_misc`）：`source_stamp.sec=-1` → `INTERNAL_ERROR`，reason `argument out of range`（`struct.pack('<Q')` 對負值擲例外，發生在 `build_canonical_bytes`，需先通過身分/演算法檢查）。規格 `message_spec_zh.md:80` 期望的是 `SCHEMA_ERROR`。確認性重跑 `t2` D 段一致（`-1`、`-2^31` 皆 `INTERNAL_ERROR`；`2^31-1,2^32-1` 為 `DIGEST_MISMATCH`，因值合法但 digest 不符）。
- (b) 「無法反序列化的 CDR 在 middleware 被丟棄、無 `VerificationEvent`」：**我方未獨立重跑**（需在 DDS 層送畸形 wire bytes，我的 in-process 測試架會在發佈前就反序列化失敗）。接受原報告 `t3` 的輸出；對規格「收到」一詞的解讀（協調者提問3）我認為合理——若把「收到」定義為「成功反序列化後」則 (b) 不成立，這是規格用語的模糊，屬文件問題而非實作漏洞。維持低度。

### CB-07　未驗證的超長字串反射到事件 — 維持（低）

**獨立 PROVEN**（`c_misc`）：4 MiB `source_id`（無有效簽章）→ `KEY_NOT_TRUSTED`，`reason` 長 4,194,361 字元、`event.source_id` 長 4,194,304；`payload_schema` 含 `\n` 與 ANSI `\x1b[31m` 原樣保留於 `reason`。威脅模型把 DoS 列非目標，維持低度；對延遲/日誌注入的實際影響未執行。

### CB-08　既有測試抓不到多數編碼突變 — 維持（資訊）

確認性重跑 `t5_mutation.py`：`未被既有測試發現的突變: 14/16`，只有移除 `sequence` 與 `linear.x` 會失敗；移除 `ttl_ms`、`source_stamp_ns`、`topic_name`、`source_id`、改 big-endian、拿掉字串長度前綴等 14 種全數通過。與原報告一致。成因（signer/verifier 共用同一 adapter，誤刪欄位兩邊一起變、合法訊息照過但保護已失、無 golden vector）論述正確。維持資訊等級。

---

## 抽查「已檢查、沒有發現問題」

協調者點名的兩項，我以獨立方法抽查，結論與原報告一致：

**編碼可唯一解碼 — 維持。** 我不重跑原本的 5 萬組隨機測試（隨機幾乎不可能命中邊界歧義），改做**靶向**測試（`c_unique`）：
```
維持  字串邊界 (source=ab,key=c) vs (source=a,key=bc)：canonical 不同=True
維持  schema/topic 邊界 (x,y) vs (xy,'')：不同=True
維持  全空字串可被四個長度前綴還原
```
每個可變長度欄位都有 `uint32` 長度前綴，其餘欄位固定寬度，故不存在欄位邊界碰撞。`t2` 另印「手寫 CDR 與 rclpy 一致: True True」，佐證 wire 層解析一致。

**沒有不持私鑰就能改變已簽章命令的方法 — 維持。** 獨立測試（`c_nomut`）：
```
維持  改 linear.x 沿用舊簽章            → DIGEST_MISMATCH（未發佈）
維持  改命令 + 改 digest、沿用舊簽章     → SIG_INVALID（未發佈）
```
加上 `t2` A 段：六個命令分量、`source_stamp`、`sequence`、`ttl`、`source`、`key`、`schema`、`version`、甚至 `0.0→-0.0` 的逐一修改**全部被拒**；digest 改 1 bit／清空／多 1 byte 亦全拒（verifier 自行重算 digest 並以重算值驗章，不信任訊息內的 `payload_digest`）。在本次範圍內未找到反例。

---

## 限制與未獨立涵蓋的範圍

「無法推翻」不等於「保證正確」。以下為我方**未獨立執行**、因而僅依賴原報告輸出或根本未測的部分：
- CB-06(b) 的 middleware 丟棄行為：未獨立重跑（需 DDS 層畸形 wire 注入）。
- 原報告的 `t1`（5 萬組唯一性/規格一致）、`t3`（CDR fuzz 785 筆）、`t6`/`t7`（零長度封包 wedge/isolation）：未逐一重跑，改以靶向唯一性測試與行號/程式碼審查替代。fuzz 僅 785 筆本就只能發現淺層問題。
- 跨語言/C++ 訂閱端看到 NUL 截斷或非 UTF-8 的實際差異（CB-03）：未執行，repo 無 C++ 消費者。
- 真實控制器對 NaN/Inf 的反應（CB-02）：未執行。
- 其他 RMW（Cyclone DDS）、arm64、跨主機、ASan/coverage-guided fuzz：未執行。
- 我方測試架更正了兩個自身缺陷（非產品問題）：`rclpy.serialization` 匯入、以及一個 namespace 測試情境中「publisher 發到 signer 實際未訂閱的 topic」造成的 NO_CAPTURE 假象（修正為發到 signer 實際監聽的全域 `/cmd_vel/raw` 後得 `OK`）。修正後結果如上。

## 給彙整者的建議

1. CB-01 與 trust store 審查的「金鑰範圍／per-robot 金鑰」議題重疊，根因同為共用金鑰，建議合併敘述並統一緩解建議。
2. CB-03 的升級路徑已由本反駁實測排除（延長 TTL 失敗），可在彙整時標為「已嘗試升級、未成功」。
3. CB-06(b) 屬規格「收到」定義的模糊，宜歸為文件澄清而非實作缺陷。
