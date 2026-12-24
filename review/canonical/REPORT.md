# 審查報告：canonical binary 編碼

- 日期：2026-12-23
- 對象：commit `b15ff2d` 的產品程式碼（未修改）；環境沿用 `review/env/`（d9d8b23）
- 平台：x86_64 容器、ROS 2 Humble、`rmw_fastrtps_cpp` 6.2.11、liboqs 0.14.0
- 標記：**PROVEN** 有實際輸出；**NOT PROVEN** 沒有足夠證據；**未執行** 沒有做

## 結論

在本次測試範圍內，沒有找到「不持有私鑰卻能改變已簽章命令」的方法。編碼本身有長度前綴、可唯一解碼，signer 與 verifier 共用同一實作，且與文件規格一致。

問題在編碼的外圍：簽章綁定的 topic 只是設定字串，不等於實際 topic 或接收者（CB-01，中）；NaN 與 Infinity 會被簽章並轉發（CB-02，低至中）；其餘為低或資訊等級。

| 編號 | 發現 | 嚴重度 | 狀態 |
|---|---|---|---|
| CB-01 | 簽章不綁定實際 topic 或接收者，可跨機器人轉送 | 中（有前提） | PROVEN |
| CB-02 | NaN / Infinity 通過簽章與驗章並發佈到 `/cmd_vel/verified` | 低至中 | PROVEN；下游影響未執行 |
| CB-03 | 同一簽章可對應多種 wire 表示（NUL 截斷、無效 UTF-8、時間別名） | 低 | PROVEN；跨語言影響未執行 |
| CB-04 | `header` 未被簽章涵蓋，文件未說明 | 低 | PROVEN |
| CB-05 | 沒有獨立的 domain separation，演算法識別不在簽章內 | 資訊 | 程式碼事實 PROVEN；可利用性 NOT PROVEN |
| CB-06 | 部分畸形輸入的回報不符規格 | 低 | PROVEN |
| CB-07 | 未驗證的超長字串會原樣反射到 `VerificationEvent` | 低 | PROVEN |
| CB-08 | 既有測試抓不到 16 種編碼突變中的 14 種 | 資訊（測試缺口） | PROVEN |

## 重現

```bash
git fetch origin claude/project-thread-h9snv0 && git checkout claude/project-thread-h9snv0
review/env/setup.sh                     # 已有 ros2-pqc-review:humble 映像可略過
review/canonical/run.sh /tmp/canon-out  # 約 75 秒，全部測試
```

以下各項引用的輸出檔都在 `review/canonical/output-2026-12-23/`，`run.sh` 會產生同名檔案。金鑰只在容器內產生。測試對象是未修改的 `signer_node` 與 `verifier_node` 程序，畸形封包由手寫 CDR 編碼器產生。

## 發現

### CB-01 簽章不綁定實際 topic 或接收者（中，有前提，PROVEN）

- 位置：`src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py:34,43,65-67,87`；`src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py:41,46,75,124`
- 原因：canonical bytes 內的 `topic_name` 是參數原文，不是 remap 或 namespace 解析後的名稱。verifier 用自己的參數重建，兩邊預設都是 `/cmd_vel/raw`。訊息中沒有接收者識別。
- 前提：（1）兩台機器人的 verifier 信任同一個 `(source_id, key_id)`；（2）部署用 remap、`__ns`，或不同網路上的預設值，沒有替每台設定不同的 `topic_name`；（3）攻擊者能在 TTL 內轉送，且該 sequence 在目標端尚未用過或過舊。
- 影響：給 robot_a 的合法命令可原封不動讓 robot_b 執行。攻擊者不能改內容。
- 重現：`t4_binding.py`，輸出 `t4_binding.txt`

```text
[remap] 轉送到 robot_b: OK published=True reason='' linear.x=1.25
[namespace] 轉送到 robot_b: OK published=True reason='' linear.x=1.25
[param] 轉送到 robot_b: DIGEST_MISMATCH published=False ...
```

- 緩解已存在但未寫入文件：以 `topic_name` 參數給每台不同名稱時會拒絕（上面第三行）。
- 可推翻的證據：文件明示一把 key 只能對應一台接收者，或明示必須用參數而非 remap；或證明 remap / namespace 下 robot_b 會拒絕。

### CB-02 NaN / Infinity 被簽章並轉發（低至中，PROVEN）

- 位置：`src/ros2_pqc_crypto/ros2_pqc_crypto/adapters/twist_adapter.py:47-52`；`signer_node.py:73-99`；`verifier_node.py:145-147`。全路徑沒有 `isfinite` 或範圍檢查。
- 前提：能發佈到 `/cmd_vel/raw`，或上游節點算出 NaN。能發佈 raw 的人本來就能送任意有限速度，所以這不增加偽造能力，屬於強健性問題。
- 影響：下游收到標示為已驗證的 NaN 或 Infinity。實際控制器如何反應：未執行。
- 重現：`t4_binding.py`（完整 raw、signer、verifier 路徑）與 `t2_verifier.py` C 段

```text
[raw->signer->verifier] 輸入 nan: OK published=True reason='' 輸出 linear.x=nan
[raw->signer->verifier] 輸入 inf: OK published=True reason='' 輸出 linear.x=inf
```

- 可推翻的證據：規格明示數值合法性由下游負責（目前兩份規格與威脅模型都沒有提到 NaN）。

### CB-03 同一簽章可對應多種 wire 表示（低，PROVEN）

- 位置：`verifier_node.py:89`（`sec * 1e9 + nanosec`，不檢查 `nanosec < 1e9`）；`verifier_node.py:100,114-115,125-126` 使用 rclpy 解碼後的字串。Humble 的 `/opt/ros/humble/share/rosidl_generator_py/resource/_msg_support.c.em:749-751` 以 `strlen` 取長度並用 `"replace"` 解碼。
- 前提：能在 `/cmd_vel/signed` 上搶先或改寫訊息。
- 現象：下列改寫都不需要私鑰，verifier 仍回報 OK。

```text
source_stamp (sec-3, nanosec+3e9): OK published=True      （另 -1、-2 亦同）
schema 附加 NUL+evil: OK published=True
source 附加 NUL+evil: OK published=True    wire=b'demo_source\x00evil' event.source_id='demo_source'
key 附加 NUL+evil: OK published=True
source_id wire=bot\xff，簽章對象為 bot+U+FFFD: OK published=True   （需 trust store 刻意含 U+FFFD）
```

- 影響：命令、sequence、TTL 的數值意義不變，且 sequence 相同，仍受 replay window 約束。實際風險是不同實作看到不同內容，例如以 wire bytes 記錄、去重或比對身分的元件。C++ 節點是否會看到 `demo_source\0evil`：未執行。
- 重現：`t2_verifier.py` B 段，輸出 `t2_verifier.txt`
- 可推翻的證據：找出這些改寫被拒絕的情況。反向來說，若能藉此改變命令、重複執行或延長 TTL，嚴重度應上調。

### CB-04 `header` 未被簽章涵蓋（低，PROVEN）

- 位置：`src/ros2_pqc_interfaces/msg/SignedTwist.msg:1`；`twist_adapter.py:38-53` 未納入；`signer_node.py:98` 有填入 `header.stamp`。
- 影響：攻擊者可任意改 `header.stamp` 與 `header.frame_id` 而驗章仍為 OK。產品內沒有元件讀取 `SignedTwist.header`，`/cmd_vel/verified` 是不含 header 的 `Twist`，所以目前沒有直接後果。風險在於日後的使用者誤信它。
- 文件：`docs/message_spec_zh.md:34-47` 的欄位語意沒有列 `header`，也沒有說它未受保護。

```text
header.stamp 改為 0: OK published=True reason=''
header.frame_id 改為 forged_frame: OK published=True reason=''
```

- 重現：`t2_verifier.py` A 段
- 可推翻的證據：文件中已有「header 未受保護」的說明，或驗章會拒絕上述修改。

### CB-05 沒有獨立的 domain separation（資訊）

- 位置：`twist_adapter.py:38-43`、`signer_node.py:94-95`、`oqs_backend.py:27-33`
- PROVEN（程式碼）：實際簽署的是裸的 32-byte SHA-256 digest，沒有使用 ML-DSA context。`payload_schema` 在 digest 內部，兼任用途標籤。`sig_scheme` 與 `hash_scheme` 不在 canonical bytes 內。
- 目前不可利用的理由：verifier 只接受 `sig_scheme=1`、`hash_scheme=1`，其餘各 255 個值全部被拒絕（`t2_verifier.txt`），所以沒有演算法降級。
- NOT PROVEN：跨協定重用。前提是同一把私鑰也替其他系統簽任意 32-byte 值，repo 內沒有這種用法。
- 建議在加入第二種演算法或第二種訊息型別之前處理。
- 可推翻的證據：證明金鑰用途已有強制隔離，則此項可移除。

### CB-06 部分畸形輸入的回報不符規格（低，PROVEN）

- 位置：`verifier_node.py:89,122,148-150`；規格 `docs/message_spec_zh.md:80`
- （a）`source_stamp` 為負時，`struct.pack('<Q')` 擲出例外，回報 `INTERNAL_ERROR` 而不是 `SCHEMA_ERROR`。未驗證的發送者可藉此製造看似 verifier 內部故障的事件。需要已知且受信任的 `source_id` 與 `key_id`，兩者都在明文訊息中。
- （b）無法反序列化的 CDR 在 middleware 層就被丟棄，callback 不會執行，因此沒有 `VerificationEvent`。規格寫「每次收到都必須發出一筆」，依賴事件統計攻擊的監控會漏掉這類封包。
- 兩者都 fail-closed，節點沒有崩潰。

```text
source_stamp=(-1,0): INTERNAL_ERROR published=False reason='Internal verification error: argument out of range'
schema.length=0x7fffffff: NO EVENT alive=True rc=None VmHWM=58 MiB
```

- 重現：`t2_verifier.py` D 段、`t3_cdr_fuzz.py 1 0 lengths`
- 可推翻的證據：（b）若規格的「收到」定義為成功反序列化之後，則不成立。

### CB-07 未驗證的超長字串會反射到事件（低，PROVEN）

- 位置：`verifier_node.py:102,120,158-160`；`SignedTwist.msg` 的 `string` 與 `uint8[]` 都沒有上限。
- 現象：不需有效簽章，4 MiB 的 `payload_schema` 或 `source_id` 會原樣放進 `reason`；後者也會再放進 `event.source_id`。換行與 ANSI 控制碼同樣保留。

```text
source_id 為 4 MiB: KEY_NOT_TRUSTED published=False reason='Key not trusted for source_id=AAAA...(4194361 chars)'
payload_schema 含換行與 ANSI: SCHEMA_ERROR published=False reason='Unexpected payload_schema: x\n[INFO] fake \x1b[31m'
```

- 威脅模型把 DoS 列為非目標，所以只列為低。對延遲的影響：未執行。
- 可推翻的證據：確認事件有長度限制或跳脫處理。

### CB-08 既有測試抓不到多數編碼突變（資訊，PROVEN）

- 位置：`src/ros2_pqc_crypto/test/test_crypto_core.py:32-41`
- 做法：在 `/tmp` 複本中對 `twist_adapter.py` 逐一移除欄位、移除長度前綴、改成 big-endian，再跑既有 4 個測試。
- 結果：`未被既有測試發現的突變: 14/16`。只有移除 `sequence` 與 `linear.x` 會失敗。移除 `ttl_ms`、`source_stamp_ns`、`topic_name` 或 `source_id` 都全數通過。
- 意義：signer 與 verifier 共用同一個 adapter，誤刪欄位時兩邊會一起改變，合法訊息照常通過，保護卻已消失。專案沒有固定的 golden vector。
- 重現：`t5_mutation.py`，輸出 `t5_mutation.txt`
- 可推翻的證據：repo 或 CI 中有其他測試能抓到這些突變。

## 已檢查、沒有發現問題

| 項目 | 結果 | 證據 |
|---|---|---|
| 編碼唯一性 | 50,000 組隨機輸入，0 碰撞，0 筆無法還原。字串有 `uint32` 長度前綴，其餘欄位固定長度 | `t1_encoding.txt`，seed 20261223 |
| 與文件規格一致 | 依規格獨立重寫的編碼器，50,000 組 0 差異（欄位順序、little-endian、UTF-8） | 同上 |
| signer 與 verifier 使用同一編碼 | 兩者都呼叫 `TwistAdapter.build_canonical_bytes`；獨立編碼器簽出的訊息也被 verifier 接受 | `signer_node.py:85`、`verifier_node.py:122`、`t2_verifier.txt` |
| 簽章涵蓋 `command` 六個分量、stamp、sequence、ttl、source、key、schema、version | 逐一修改都被拒絕，包含 0.0 改 -0.0 | `t2_verifier.txt` A 段 |
| 摘要與 payload 一致 | verifier 自行重算，並用重算值驗章，不信任訊息中的 `payload_digest`；空值、改 1 bit、多 1 byte 都拒絕 | `verifier_node.py:131-135` |
| 負零、極小值、極大值、sNaN | 編碼與驗章正常，輸出值不變（sNaN 只確認被接受，未比對輸出位元） | `t2_verifier.txt` C 段 |
| 畸形簽章（空、1 byte、±1 byte、全 0、全 ff、多 1 MiB） | 全部 `SIG_INVALID`，節點存活 | `t2_verifier.txt` D 段 |
| 偽造長度欄位 | 6 個可變長度欄位各試 4 種長度，未崩潰，VmHWM 維持 58 MiB | `t3_lengths.txt` |
| CDR fuzz | seed 20261223 與 20261224，共 785 筆。0 崩潰，接受 14 筆，命令全部未改變 | `t3_fuzz_a.txt`、`t3_fuzz_b.txt` |
| 零長度封包 | 會讓送出它的 writer 自己停住，既有的合法 publisher 不受影響（10 個 writer 各送 50 筆後，合法訊息 30/30 OK） | `t6_wedge.txt`、`t7_*.txt` |

## 限制與未執行

- Fuzz 只有 785 筆，因為每筆無回應的封包要等 0.15 秒。這能發現淺層問題，不能證明解析器安全。
- 未執行：Cyclone DDS 等其他 RMW、arm64、跨主機、C++ 訂閱端、真實控制器對 NaN 的反應、ASan 或 coverage-guided fuzz。
- 測試過程更正過一次誤判：首次以最終腳本執行時，fuzz 報了一筆「接受已改變的命令」。原因是測試架把前一筆 ping 較晚到的 `/cmd_vel/verified` 算到下一筆。修正為等待收齊後，同一 seed 的同一變異（offset 9，位於未簽章的 `header.stamp`）輸出命令與簽署命令相同。
- `node_logs.txt` 中的 `ExternalShutdownException` 是測試結束時送 SIGTERM 造成的，不是崩潰。
- `t3_lengths.txt` 的「最後 ping」印出 Twist 內容而非 `True`，代表收到了驗證後的訊息，也就是成功。

## 給反駁者的優先順序

1. CB-01 的前提是否合理，以及嚴重度「中」是否過高。
2. CB-03 能否升級為改變命令、重複執行或延長 TTL。本次沒有做到。
3. CB-06（b）對規格「收到」一詞的解讀。
