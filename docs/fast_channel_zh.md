# 低延遲後量子安全通道（ros2_pqc_fast）

把控制命令從操作端直接送到機器人端的安全通道。取代「raw → signer → signed → verifier → verified」這條多節點路徑，
既有套件不受影響，兩者可以並存。量測結果與限制見 [review/fast-secure/REPORT.md](../review/fast-secure/REPORT.md)。

## 與簽章管線的差別

| 性質 | 簽章管線（既有） | 本通道 |
|---|---|---|
| 竄改、偽造 | 逐筆 ML-DSA-44 | 逐筆 AES-256-GCM，金鑰由雙向 ML-DSA-44 認證的握手產生 |
| 內容保密 | 無，明文 | **新增** |
| 前向保密 | 無 | **新增**：X25519 + ML-KEM-768 臨時金鑰，每 120 秒更換 |
| 重放 | 序號 + 時間 | 每個 session 的計數器。節點重啟後舊 session 的金鑰不存在，舊命令無法解開 |
| TTL | 比對兩端系統時鐘，需同步在 100 ms 內 | 握手時取得兩端時鐘差的上界，**不需對時**，也不受系統時鐘跳動影響 |
| 機器人之間 | 靠 `command_scope` | 握手綁定接收端身分、scope、topic 與型別 |
| 機器人身分 | 操作端不驗證對方 | **新增**：操作端會驗證機器人的簽章 |
| 不可否認性 | 每筆命令執行前就有簽章 | **改變**：命令執行後才補上批次簽章（預設每秒一次）。5 秒內沒有簽章就關閉 session，但操作端可以重新連線 |
| `/cmd_vel/raw`、`/cmd_vel/verified` 明文 topic | 存在，需要 SROS2 | 直接使用 API 時不存在；使用相容閘道時仍存在，只留在本機 |
| 多個接收端 | 一筆簽章大家都能驗 | 每個接收端各自一個 session，要分別送 |
| 多個操作端 | 依 `source_id` 各自檢查 | 同一台機器人信任多個操作端時，命令會交錯執行，沒有優先權或仲裁 |

不可否認性的差別：在批次簽章到達之前，接收端無法向第三方證明命令來自誰，因為雙方持有同一把對稱金鑰。
操作端可能送出命令後拒絕簽章：每個 session 最多約 5 秒的命令沒有證據，而且可以重新連線再重複，
**未簽章的命令總量沒有上限**。設定 `audit_log` 時，沒有等到簽章的命令也會記錄，並標明未簽章。

## 安裝後的預設行為

1. 沒有設定金鑰時，`Publisher`、`Subscription`、`Sender`、`Receiver` 與閘道一律拒絕啟動。沒有「不加密」的選項。
2. 沒有有效 session 時，`publish()` 回傳 `false`，不排隊也不送出。
   回傳 `true` 只代表已交給有效的 session，**不代表機器人已收到**。接收端剛停止或重啟時，最長約 500 ms 內仍可能回傳 `true`。
3. 載入工作區（`source install/setup.bash`）後，`ROS_LOCALHOST_ONLY` 預設為 1，所以一般 ROS 2 topic 不會離開本機。
   **這會讓其他主機的 RViz 等工具看不到 topic。** 需要時在 `source` 之前設定 `ROS_LOCALHOST_ONLY=0`，並改用 SROS2 或 VPN 保護。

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

- 輪替：`pqc_setup rotate`，把新公鑰加到對方，重啟節點，再於對方 `pqc_setup revoke --source-id <來源> --key-id <舊的>`。
- 撤銷：執行中的 session 約 1 秒內關閉。trust store 遺失或損毀時，同樣關閉所有 session。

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
| `shared_memory` | true | 接收端選項。操作端經 127.0.0.1 連線、且為同一使用者、同一 PID namespace 時使用共享記憶體，否則使用 UDP。共享記憶體的內容上限為 1984 bytes，超過會丟出例外；要送更大的訊息請設 `false` |
| `rekey_s` | 120 | 更換金鑰的間隔。更換一直失敗時，舊 session 再過 60 秒後停用 |
| `audit_period_ms` | 1000 | 批次簽章間隔 |
| `audit_log` | 無 | 接收端把命令與簽章寫成 JSONL，第三方只憑公鑰即可驗證。每行含前一行的雜湊，可看出中間被刪改（檔尾被截斷看不出來）。寫檔失敗時關閉 session，不再接受命令 |

`predict` 只對週期性命令有效。第一筆與不規則的命令要等執行緒被喚醒；需要低延遲時用 `spin`，每一端各占用一顆 CPU。

## 協定

| 步驟 | 方向 | 內容 |
|---|---|---|
| INIT | 操作端 → 機器人 | 臨時 X25519 與 ML-KEM-768 公鑰、身分、接收端身分、scope/topic/型別的雜湊 |
| COOKIE | 機器人 → 操作端 | 證明 INIT 來源位址真實的 cookie，操作端帶著它重送 INIT。機器人在此之前不做公鑰運算，也不保留狀態 |
| RESPONSE | 機器人 → 操作端 | X25519 公鑰、ML-KEM 密文；加密的身分與對整段交換的 ML-DSA-44 簽章 |
| AUTH | 操作端 → 機器人 | 加密的時鐘讀數與 ML-DSA-44 簽章 |
| CONTROL | 機器人 → 操作端 | 接受；之後每 100 ms 一次存活訊息 |

- 工作階段金鑰由 X25519 與 ML-KEM 兩個共享秘密經 HKDF-SHA256 導出，綁定完整交換內容。只有一套演算法，沒有協商，所以沒有降級空間。
- 認證只用 ML-DSA-44，沒有再疊加傳統簽章。
- 命令的 32 bytes 標頭是明文但受認證保護，內容經 AES-256-GCM 加密。身分名稱在 INIT 中是明文。
- 時鐘：機器人記下送出 RESPONSE 的時間，操作端之後才讀自己的時鐘並簽名。兩者相減所得的命令年齡只會高估，不會低估
  （不計兩端時鐘在同一 session 內的頻率誤差）。

## 使用限制

- `fork()` 之後的子行程不能使用原本的 `Sender`、`Receiver`，會丟出例外，避免重複使用 nonce。請在 `fork()` 之後再開啟。
- 設定檔、trust store 與公鑰檔不可讓群組或其他人寫入，否則拒絕載入。
- 同一個 `Receiver` 不能在兩個執行緒同時 `receive()`。

## 不在防護範圍

- 主機被入侵、或同一使用者下的惡意程式。
- 網路上的攻擊者丟棄封包或佔滿頻寬。
- 握手洪水：偽造來源位址無效。但能收到回覆、且與操作端同一 IP 的攻擊者（同主機的其他程式、同一 NAT 後的使用者、路徑上的攻擊者），
  在洪水持續期間可以**完全阻擋新的連線**。已建立的連線不受影響。
- 流量分析：何時送命令、命令長度、雙方身分名稱都看得到。
- 這是自行組合的協定，使用標準演算法與 OpenSSL、liboqs 實作，但**沒有經過外部密碼學審查或形式驗證**。liboqs 專案本身建議不要用於正式環境。
