# 低延遲後量子安全通道（ros2_pqc_fast）

把控制命令從操作端直接送到機器人端的安全通道。取代「raw → signer → signed → verifier → verified」這條多節點路徑，
既有套件不受影響，兩者可以並存。量測結果與限制見 [review/fast-secure/REPORT.md](../review/fast-secure/REPORT.md)，整體架構與跨主機的第二層見 [architecture_fast_zh.md](architecture_fast_zh.md)。

## 與簽章管線的差別

| 性質 | 簽章管線（既有） | 本通道 |
|---|---|---|
| 竄改、偽造 | 逐筆 ML-DSA-44 | 逐筆 AES-256-GCM 加上逐筆一次性簽章，金鑰都由 ML-DSA-44 認證 |
| 內容保密 | 無，明文 | **新增** |
| 前向保密 | 無 | **新增**：X25519 + ML-KEM-768 臨時金鑰，每 120 秒更換 |
| 重放 | 序號 + 時間 | 每個 session 的計數器。節點重啟後舊 session 的金鑰不存在，舊命令無法解開 |
| TTL | 比對兩端系統時鐘，需同步在 100 ms 內 | 握手時取得兩端時鐘差的上界，**不需對時**，也不受系統時鐘跳動影響 |
| 機器人之間 | 靠 `command_scope` | 握手綁定接收端身分、scope、topic 與型別 |
| 機器人身分 | 操作端不驗證對方 | **新增**：操作端會驗證機器人的簽章 |
| 不可否認性 | 每筆命令執行前就有簽章 | 相同：每筆命令執行前就驗過一次性簽章，沒有有效簽章就不執行 |
| `/cmd_vel/raw`、`/cmd_vel/verified` 明文 topic | 存在，需要 SROS2 | 直接使用 API 時不存在；使用相容閘道時仍存在，只留在本機 |
| 多個接收端 | 一筆簽章大家都能驗 | 每個接收端各自一個 session，要分別送 |
| 多個操作端，或同一主機的多個節點 | 依 `source_id` 各自檢查 | 各自一個 session，互不影響，每個身分同時最多 32 個。命令會交錯執行，沒有優先權或仲裁 |

一次性簽章的證據鏈是「操作端的 ML-DSA-44 公鑰 → 64 把一次性公鑰 → 這一筆命令」。設定 `audit_log` 後會寫下證據，
之後任何人只憑操作端的公鑰就能驗證，不需要信任機器人：

```bash
python3 -m ros2_pqc_fast.evidence audit.jsonl commander-identity-1.pub
```

每行寫明 scope、topic 與型別，驗證時會核對它們就是操作端簽過的，並拒絕重複列出的命令。
平時每秒用一個 ML-DSA-44 批次簽章涵蓋該段命令，紀錄較小；批次簽章 5 秒內沒有到達時，改寫下一次性簽章本身，證據力相同。
命令交給應用程式之後才寫檔：程式正常關閉、金鑰被撤銷或連線中斷時都會寫完；**程式被強制終止或主機斷電時，最後數秒的紀錄會遺失**。
一次性私鑰只在操作端記憶體。不要從執行中的虛擬機快照還原操作端，否則同一把金鑰可能被重複使用。

## 安裝後的預設行為

1. 沒有設定金鑰時，`Publisher`、`Subscription`、`Sender`、`Receiver` 與閘道一律拒絕啟動。沒有「不加密」的選項。
2. 沒有有效 session，或備妥的一次性金鑰用完時，`publish()` 回傳 `false`，不排隊也不送出，也不會改送沒有簽章的命令。
   平時備有約 512 筆的量，用掉後在背景補充。
   回傳 `true` 只代表已交給有效的 session，**不代表機器人已收到**。接收端剛停止或重啟時，最長約 500 ms 內仍可能回傳 `true`。
   接收端主動關閉 session（例如金鑰被撤銷）時會通知操作端，之後立刻回傳 `false`。
3. 載入工作區（`source install/setup.bash`）會把 `ROS_LOCALHOST_ONLY` 設為 1，所以一般 ROS 2 topic 不會離開本機。
   **這會讓其他主機的 RViz 等工具看不到 topic。** 要讓它們上網路時，請改用 SROS2 或 VPN 保護，並選一種設定方式：
   - 載入前設定 `ROS2_PQC_LOCAL_TOPICS=0`，之後 `ROS_LOCALHOST_ONLY` 維持 ROS 的設定。
   - 載入後設定 `ROS_LOCALHOST_ONLY=0`。

   載入前設定 `ROS_LOCALHOST_ONLY=0` **沒有作用**：ROS 自己的設定檔在沒有人設定時也會設成 0，兩者無法分辨，所以一律採用較安全的 1。
   已設定 `ROS_SECURITY_ENABLE=true` 且 `ROS_SECURITY_STRATEGY=Enforce` 時不做任何改變，因為 topic 已由 SROS2 加密。
   沒有載入工作區就啟動的程式不受這項設定影響。

   副作用：`ROS_LOCALHOST_ONLY=1` 時，`rmw_fastrtps_cpp` 會忽略 Fast DDS 設定檔指定的傳輸方式，改用本機 UDP 與共享記憶體。
   若你用設定檔關閉共享記憶體，例如避開節點被 `kill -9` 後恢復緩慢的問題（P1-29），請選擇上面的方式放行，並自行限制網路介面。

目前只有設定在 `channels` 裡的 topic 會走這條通道。其他 topic、service 與 action 不會自動加密。

## 設定

```bash
# 機器人
ros2 run ros2_pqc_fast pqc_setup init --source-id robot_1 --scope /robot_1
ros2 run ros2_pqc_fast pqc_setup channel /cmd_vel --listen 0.0.0.0:47800
# 操作端
ros2 run ros2_pqc_fast pqc_setup init --source-id commander_1 --scope /robot_1
ros2 run ros2_pqc_fast pqc_setup channel /cmd_vel --to robot_1 --address <機器人位址>:47800
# 把兩邊的 identity-1.pub 複製到對方，核對畫面上的 fingerprint，再各自執行
ros2 run ros2_pqc_fast pqc_setup trust --source-id <對方> --public-key <對方的 .pub> --fingerprint <核對過的值>
```

設定放在 `/etc/ros2_pqc`，可用 `--dir` 與環境變數 `ROS2_PQC_CONFIG` 改變。私鑰只存在產生它的主機上，權限必須是 0600，否則拒絕啟動。
每台機器人與每個操作端都要有自己的身分。

以 `pqc_fleet` 設定的主機請用 `pqc_fleet`；`pqc_setup` 會拒絕修改它的檔案。

- 輪替：`pqc_setup rotate`，把新公鑰加到對方，重啟節點，再於對方 `pqc_setup revoke --source-id <來源> --key-id <舊的>`。
- 撤銷：執行中的 session 約 1 秒內關閉。trust store 遺失或損毀時，同樣關閉所有 session。
- trust store 的每一項可以加 `not_after`（1970 年起的秒數，到期後不再信任，依本機系統時鐘），以及 `commands: false`（只對它送命令，不接受它的命令）。

## 使用

C++：

```cpp
#include <ros2_pqc_fast/ros.hpp>
ros2_pqc_fast::Publisher<geometry_msgs::msg::Twist> pub(*node, "/cmd_vel");
if (!pub.publish(message)) { /* 沒有安全連線，沒有送出 */ }
ros2_pqc_fast::Subscription<geometry_msgs::msg::Twist> sub(
    *node, "/cmd_vel", [](const auto& message, const pqcf::Received& info) { /* ... */ });
```

callback 在通道自己的執行緒上執行，不經過 ROS executor；與其他 callback 共用的資料要自行加鎖。

Python：

```python
from ros2_pqc_fast import TWIST, Receiver, Sender, decode_twist, encode_twist
Sender('/cmd_vel', TWIST).send(encode_twist(message))
receiver = Receiver('/cmd_vel', TWIST)
item = receiver.receive(0.1, decode_twist)   # (message, source_id, key_id, counter, age_ns) 或 None
```

不能改程式的節點（Nav2、teleop、底盤驅動）使用閘道，會多兩次一般 topic 傳輸：

```bash
ros2 launch ros2_pqc_fast secure_cmd_vel.launch.py role:=robot     plain_topic:=/cmd_vel          # 收到後發佈到本機 /cmd_vel
ros2 launch ros2_pqc_fast secure_cmd_vel.launch.py role:=commander plain_topic:=/cmd_vel_teleop   # 由本機 /cmd_vel_teleop 送出
```

`plain_topic` 必須指定。兩端看得到彼此的 topic 時（例如同一台主機），**兩邊要用不同名稱**，否則會形成迴圈；
閘道偵測到這種情形會停止轉送並記錄錯誤。

開機自動啟動：修改 `systemd/pqc-gateway@.service` 內的 `WORKSPACE` 與 `User`，複製到 `/etc/systemd/system/`，執行
`systemctl enable --now pqc-gateway@robot`。

閘道停止或連線中斷時不會代發停止命令。**馬達端必須自己設定逾時停止。**

## 一個操作端對多台機器人

每台機器人用自己的 `source_id` 與自己的 topic，同一群組使用相同的 `--scope`。操作端為每台加一個 channel，每台各呼叫一次 `publish()`：

```bash
ros2 run ros2_pqc_fast pqc_setup init --source-id commander_1 --scope /fleet_a
ros2 run ros2_pqc_fast pqc_setup channel /robot_1/cmd_vel --to robot_1 --address <位址 1>:47800
ros2 run ros2_pqc_fast pqc_setup channel /robot_2/cmd_vel --to robot_2 --address <位址 2>:47800
```

命令綁定單一機器人，被導向同群組的另一台時會被拒絕。目前沒有一次送給整個群組的功能。

## 通道選項

| 選項 | 預設 | 說明 |
|---|---|---|
| `ttl_ms` | 500 | 操作端寫入的有效時間；接收端的值是上限，兩端應設成一樣。握手來回超過 `ttl_ms` 的四分之一時會重新握手，網路延遲較高時要調大 |
| `wait` | `predict` | `predict`：依命令週期，在預計到達前短暫輪詢；`block`：不輪詢；`spin`：持續輪詢，占用一顆 CPU |
| `spin_budget` | 0.2 | `predict` 在預計時間前後各最多輪詢週期的多少比例。約每 500 筆容許 1 筆落在輪詢外 |
| `shared_memory` | true | 任一端設為 `false` 就使用 UDP。操作端經 127.0.0.1 連線、且為同一使用者、同一 PID namespace 時使用共享記憶體，否則使用 UDP。共享記憶體的內容上限為 2096 bytes。第一次超過時 `send()` 回傳 `false`，並自動改用 UDP 重新連線（約 100 ms），之後上限為 60000 bytes |
| `rekey_s` | 120 | 更換金鑰的間隔。更換一直失敗時，舊 session 再過 60 秒後停用 |
| `audit_period_ms` | 1000 | 批次簽章間隔。只影響紀錄大小，不影響命令執行前的簽章檢查 |
| `audit_log` | 無 | 接收端把命令與簽章寫成 JSONL，第三方只憑公鑰即可驗證。每行含前一行的雜湊，可看出中間被刪改（檔尾被截斷看不出來）。寫檔失敗時關閉 session，不再接受命令；恢復可寫後補寫並自動恢復。設有 `audit_max_mb` 時，磁碟寫滿會先刪除最舊的一份 |
| `audit_max_mb` | 0 | 證據檔的總空間上限（MB），0 為不限。分成 8 份輪替，寫滿的改名為 `<檔名>.<編號>`，超過上限時刪除最舊的一份；雜湊鏈跨檔延續 |

`predict` 只對週期性命令有效。第一筆與不規則的命令要等執行緒被喚醒；需要低延遲時用 `spin`，每一端各占用一顆 CPU。

## 協定

| 步驟 | 方向 | 內容 |
|---|---|---|
| INIT | 操作端 → 機器人 | 臨時 X25519 與 ML-KEM-768 公鑰、身分、接收端身分、scope/topic/型別的雜湊 |
| COOKIE | 機器人 → 操作端 | 證明 INIT 來源位址真實的 cookie，操作端帶著它重送 INIT。機器人在此之前不做公鑰運算，也不保留狀態 |
| RESPONSE | 機器人 → 操作端 | X25519 公鑰、ML-KEM 密文；加密的身分與對整段交換的 ML-DSA-44 簽章 |
| AUTH | 操作端 → 機器人 | 加密的時鐘讀數、發佈者編號與 ML-DSA-44 簽章。編號由每個 `Sender` 隨機產生；新 session 只取代同一編號的舊 session |
| CONTROL | 機器人 → 操作端 | 接受；之後每 100 ms 一次存活訊息；關閉 session 時通知一次 |
| ALIVE | 操作端 → 機器人 | 每秒一次存活訊息，結束時道別。5 秒沒有收到時，機器人關閉該 session |
| KEYS | 操作端 → 機器人 | 64 把一次性公鑰與 ML-DSA-44 簽章，綁定這次交換、通道與第一把的編號。收到確認後才會使用 |
| DATA | 操作端 → 機器人 | 加密的命令與第 *n* 把金鑰的一次性簽章，*n* 就是命令的計數器 |

- 工作階段金鑰由 X25519 與 ML-KEM 兩個共享秘密經 HKDF-SHA256 導出，綁定完整交換內容。只有一套演算法，沒有協商，所以沒有降級空間。
- 認證只用 ML-DSA-44，沒有再疊加傳統簽章。第二層隧道的身分則是 ML-DSA-65 與 Ed25519 複合。
- 不同 session 的命令沒有共同順序。同一主機的兩個節點，或同一個節點更換 session 的前後，路徑上的攻擊者都可以延遲其中一方，
  但不超過 `ttl_ms`。需要「停止優先」時，請由機器人端的節點（例如 `twist_mux`）仲裁。
- 協定版本為 3，與舊版不相容，兩端要一起升級。
- 一次性簽章是 LM-OTS，SHA-256/192，共享記憶體用 w=2（2448 bytes），UDP 用 w=4（1248 bytes，`Twist` 一個封包就裝得下）。
  計數器只增不減，私鑰只在記憶體，`fork()` 後拒絕使用，所以同一把不會簽兩筆不同的命令。
- 命令的 32 bytes 標頭是明文但受認證保護，內容經 AES-256-GCM 加密。身分名稱在 INIT 中是明文。
- 時鐘：機器人記下送出 RESPONSE 的時間，操作端之後才讀自己的時鐘並簽名。兩者相減所得的命令年齡只會高估，不會低估
  （不計兩端時鐘在同一 session 內的頻率誤差）。

## 使用限制

- `fork()` 之後的子行程不能使用原本的 `Sender`、`Receiver`，會丟出例外，避免重複使用 nonce。請在 `fork()` 之後再開啟。
- 設定檔、trust store 與公鑰檔不可讓群組或其他人寫入，否則拒絕載入。
- 同一個 `Receiver` 不能在兩個執行緒同時 `receive()`。
- 另一個執行緒呼叫 `close()` 不會中斷進行中的 `receive()`，它會等到逾時或收到命令。請用較短的逾時（例如 0.1 秒）迴圈呼叫。
- Ctrl-C 會中止 `receive()`。但自訂的訊號處理函式若丟出 `Exception` 的子類別，在傳入解碼函式時可能被忽略；請改用旗標，或丟出 `BaseException` 的子類別。

## 不在防護範圍

- 主機被入侵、或同一使用者下的惡意程式。
- 網路上的攻擊者丟棄封包或佔滿頻寬。
- 握手洪水：偽造來源位址無效。但能收到回覆、且與操作端同一 IP 的攻擊者（同主機的其他程式、同一 NAT 後的使用者、路徑上的攻擊者），
  在洪水持續期間可以**完全阻擋新的連線**。已建立的連線不受影響。
- 流量分析：何時送命令、命令長度、雙方身分名稱都看得到。跨主機時請搭配 IPsec，名稱就不會以明文出現在網路上。
- 這是自行組合的協定，使用標準演算法與 OpenSSL、liboqs 實作，但**沒有經過外部密碼學審查或形式驗證**。liboqs 專案本身建議不要用於正式環境。
