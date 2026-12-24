# 一個指令保護整台 ROS 2 機器人（pqc_fleet）

**行為改變：載入工作區後，節點預設要求保護，沒設定的主機會拒絕啟動節點。只跑示範時，請在載入前設定 `export ROS_SECURITY_ENABLE=false`。**

原型，ROS 2 Humble。既有節點不改程式。底層是 ROS 2 內建的 SROS2（DDS Security）；會移動機器人的命令可另外加上逐筆後量子簽章。
測試與限制見 [review/one-command/REPORT.md](../review/one-command/REPORT.md)。**沒有經過外部密碼學審查，不能宣稱可正式量產。**

## 使用

第一台主機：

```bash
source /ros2_ws/install/setup.bash
pqc_fleet secure --name robot_1       # 需要時會自行呼叫 sudo
. /etc/ros2_pqc/current/env          # 目前的終端機；之後的登入 shell 會自動載入
```

再加入一台：

```bash
pqc_fleet invite                                       # 在第一台執行，印出一次性配對碼，10 分鐘內有效；操作站要加 --operator
pqc_fleet join <第一台位址> <配對碼> --name robot_2      # 在新主機執行
```

檢查哪些通訊沒有保護、怎麼修：

```bash
pqc_fleet check
```

載入工作區但還沒設定的主機，節點會拒絕啟動，不會改用明文。

## 哪些流量有後量子保護

**SROS2 本身不是後量子加密。** 它用 ECDSA P-256 驗證身分、用傳統金鑰交換，內容以 AES-GCM 加密。

| 流量 | 保護 | 後量子 |
|---|---|---|
| 所有 topic、service、action、參數與節點探索 | DDS Security | **沒有** |
| 用 `--command` 指定的控制命令 topic | 逐筆一次性簽章、X25519 + ML-KEM-768、AES-256-GCM | 有 |
| 以 action 或 service 下的命令，例如導航目標 | DDS Security | **沒有**，也沒有逐筆簽章 |
| 跨主機，`network vpn` | 上列保護，再加上 VPN | 由 VPN 決定，工具不會檢查 VPN 的演算法 |
| 跨主機，`network classical` | 只有上列保護 | 除了控制命令以外**沒有**：可能被錄下，日後再解密 |
| 加入群組的配對 | 80 bits 一次性配對碼，HMAC-SHA256 | 有（對稱式）；內容不加密，名稱、位址與公鑰看得到 |
| 群組設定檔（成員、憑證） | ML-DSA-44 與 Ed25519 都要通過 | 有 |

## 控制命令

```bash
pqc_fleet join <位址> <配對碼> --name robot_1 --command /cmd_vel --address <本機位址>   # 機器人
pqc_fleet secure --name station --operator --address <本機位址>                          # 操作站
```

- 使用控制命令的主機改用 `rmw_pqc_cpp`。它把所有呼叫原封不動交給 `rmw_fastrtps_cpp`，只有命令 topic 改走 `ros2_pqc_fast`。
  只用 SROS2 的主機仍使用原廠的 `rmw_fastrtps_cpp`。
- 命令 topic 的 DDS 資料一律不交給節點。群組成員直接用 DDS 發到 `/cmd_vel` 也不會被執行。
- 在這些主機上，速度或軌跡型別（`Twist`、`JointTrajectory` 等）的 topic 若沒有設定成命令，會拒絕建立，並顯示要執行的指令。
  不需要逐筆簽章的，加入時用 `--dds-only <topic>`。
- 機器人上可以有多個訂閱者，例如底盤驅動、`ros2 topic echo` 與 `rosbag2`。操作站只能發送，不能訂閱。
- 沒有連線時命令不會送出，節點繼續執行並記錄錯誤。**馬達端必須自己設定逾時停止。**
- 每台機器人的命令 topic 名稱要不同，例如 `/robot_1/cmd_vel`。機器人不接受其他機器人的命令。

## 跨主機

預設 DDS 不離開本機。需要跨主機時，先讓每台主機加入同一個 VPN，再執行：

```bash
pqc_fleet network vpn --address <本機的 VPN 位址>
```

DDS 只使用該 VPN 位址，並直接聯絡其他成員，所以 VPN 不必支援 multicast。VPN 中斷時通訊停止，不會改走一般網路。
不使用 VPN 時，要明確選擇 `pqc_fleet network classical --address <位址>`。

- `ROS_LOCALHOST_ONLY` 由工具依 `network` 設定（`off` 為 1，其他為 0），不必另設 `ROS2_PQC_LOCAL_TOPICS`；那個變數只用於沒有 SROS2 保護的 topic。
- 先啟動 VPN 再啟動節點。VPN 介面被重新建立後，也要重啟節點。
- [加速版架構](architecture_fast_zh.md)中的 IPsec **沒有納入一鍵設定**：需要自行編譯 strongSwan 6.2.0，Ubuntu 22.04 套件庫提供的是 5.9.5。
  已自行架好 IPsec 時選 `classical`，由 IPsec 在底下保護；工具不會知道它的存在。
- 防火牆要開 UDP 7400 起的 DDS 埠；有控制命令時加開 UDP 47800 起；配對與更新使用 TCP 47799。
- 成員名冊（名稱、位址、命令 topic）只回答給能以成員金鑰簽章的主機。TCP 47799 的內容有簽章但沒有加密，能監聽該網路的人看得到；要隱藏名冊，請讓它也走 VPN。

## 換金鑰與撤銷

```bash
pqc_fleet serve                 # 管理主機：回應其他主機的更新與換鑰
pqc_fleet update                # 其他主機：取得最新成員名單；--every 60 會持續執行
pqc_fleet renew                 # 更換本機的所有金鑰，之後重啟本機節點
pqc_fleet revoke robot_2        # 管理主機：移除成員
```

- 換金鑰只需重啟該台的節點，其他主機繼續執行。
- 撤銷要等各主機 `update` 才生效。控制命令約 1 秒內停止；**一般 topic 要等各主機重啟節點**，可以一台一台來。

## 金鑰在哪裡

私鑰只存在產生它的主機，權限 0600。`/etc/ros2_pqc/authority` 可以讓新主機加入，只有 root 能讀，
要備份，並建議放在操作站而不是機器人上。`/etc/ros2_pqc` 屬於 root，只有節點要讀的兩把私鑰屬於執行節點的使用者；該使用者由 `sudo` 自動判斷，或用 `--user` 指定。

## 不在防護範圍

- 群組成員之間的權限：每個成員都能使用所有一般 topic、service 與 action。被入侵的一台可以影響其他台的這些通訊。
- 主機被入侵，或同一使用者下的惡意程式。
- 不載入工作區、也不載入 `env` 就啟動的程式。`check` 會找出本機正在執行的這類程式。
