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

結束碼 0 代表沒有找到未保護的通訊，1 代表有，2 代表有些行程看不到或無法判斷。一般使用者看不到其他使用者的節點，
要一併檢查請用 `pqc_fleet check --root`。

載入工作區但還沒設定的主機，節點會拒絕啟動，不會改用明文。

**從舊版升級**：通道協定不相容，請一起升級所有主機。之後在管理主機執行 `pqc_fleet renew`，其他主機執行 `pqc_fleet update`，再重啟節點；
命令證據與新的信任規則從這時開始生效。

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
- 同一台主機可以有多個節點發佈同一個命令 topic，例如導航與停止按鈕。它們的命令會交錯執行，沒有優先順序；
  需要停止優先時，請在機器人端用 `twist_mux` 之類的節點仲裁。
- 節點停頓後，不會執行超過 500 ms 的舊命令。節點要求 `deadline` 事件時會拒絕建立，因為命令不經過 DDS，該事件不會觸發；請改用計時器。
- 在這些主機上，速度或軌跡型別（`Twist`、`JointTrajectory` 等）的 topic 若沒有設定成命令，會拒絕建立，並顯示要執行的指令。
  不需要逐筆簽章的，加入時用 `--dds-only <topic>`。
- 機器人上可以有多個訂閱者，例如底盤驅動、`ros2 topic echo` 與 `rosbag2`。操作站只能發送，不能訂閱。
  **第一個啟動的訂閱者負責接收並分送給其他訂閱者。** 它被暫停（Ctrl-Z）時，其他訂閱者也收不到命令，並會記錄是哪個行程；請先啟動底盤驅動。
- `JointTrajectory` 等含有陣列的型別在同一台主機上也走 UDP，因為共享記憶體一次只能放 2096 bytes。`Twist` 不受影響。
- 沒有連線時命令不會送出，節點繼續執行並記錄錯誤。**馬達端必須自己設定逾時停止。**
- 每台機器人的命令 topic 名稱要不同，例如 `/robot_1/cmd_vel`。只有操作站與本機節點能對一台主機下命令，機器人之間不行。
- 事後增加命令 topic：先在管理主機執行 `pqc_fleet allow robot_1 /arm/command`，再到機器人執行 `pqc_fleet renew --command /arm/command`。
  需要核可，是因為操作站之後只會把這個 topic 送給這台機器人。`--command` 是增加，移除用 `--remove-command`。
- 同一個網路命名空間（例如兩個 `--network host` 的容器）只能放一個有命令 topic 的成員，第二個會因為連接埠被占用而拒絕啟動。

### 命令證據

機器人會把收下的每一筆命令與操作站的簽章寫到 `/etc/ros2_pqc/evidence`，檢查與讀取：

```bash
pqc_fleet evidence            # 驗證全部簽章，列出筆數與時間
pqc_fleet evidence --print    # 逐筆列出
```

- **「收下」不等於「執行」**：命令已通過簽章、時間與順序檢查，但節點忙碌、停頓或內容不合型別時，仍可能丟棄它。
  所以證據能證明是誰下的命令，不能證明機器人照做了。
- 每個命令 topic 最多使用 1024 MB，超過時刪除最舊的部分並記錄在日誌。加入時用 `--evidence-mb` 改變，`0` 為不保留。
  一筆 `Twist` 約 360 bytes，50 Hz 約可保留 14 至 16 小時。操作站能靠大量送出命令擠掉舊證據；要長期保存，請定期備份到別處。
- **磁碟寫滿時，先刪除這個 topic 最舊的證據；沒有可刪的，機器人就停止接受命令**，因為沒有證據就不執行。空間恢復後 1 至 2 秒內會自動恢復，
  不必重啟節點。`secure`、`join` 與 `check` 會在空間可能不足時提醒。
- 簽章證明「操作站為這個 topic 簽過這筆命令」。時間、接收者與「有沒有被刪除」由機器人自己記錄，沒有操作站的簽章；要防止機器人端刪改，請另外備份到別處。
- 程式被強制終止或斷電時，最後數秒會遺失。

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
- `update` 會確認收到的是目前的名冊，不是別人重送的舊名冊。攻擊者仍可以阻斷連線，這時 `update` 會回報錯誤。
- 從備份還原 `/etc/ros2_pqc/authority` 後，備份之後的撤銷會消失，**必須重新執行一次 `revoke`**。
- 成員名冊（名稱、位址、命令 topic）只回答給能以成員金鑰簽章的主機。TCP 47799 的內容有簽章但沒有加密，能監聽該網路的人看得到；要隱藏名冊，請讓它也走 VPN。

## 換金鑰與撤銷

```bash
pqc_fleet serve                 # 管理主機：回應其他主機的更新與換鑰
pqc_fleet update                # 其他主機：取得最新成員名單；--every 60 會持續執行
pqc_fleet renew                 # 更換本機的所有金鑰，之後重啟本機節點；舊金鑰最多再有效 1 小時
pqc_fleet renew --revoke-old    # 金鑰可能外洩時使用：舊金鑰立刻作廢
pqc_fleet revoke robot_2        # 管理主機：移除成員
```

- 換金鑰只需重啟該台的節點，其他主機繼續執行。重啟之前，執行中的節點仍使用舊金鑰，所以預設讓舊金鑰再有效 1 小時。
- 用 `--revoke-old` 作廢的金鑰不能再下命令，但 1 小時內仍能向管理主機取得成員名冊，否則換鑰途中斷線的主機會無法恢復。
- 撤銷、換金鑰與 `--revoke-old` 都要等各主機 `update` 才生效。控制命令約 1 秒內停止；**一般 topic 要等各主機重啟節點**，可以一台一台來。

## 金鑰在哪裡

私鑰只存在產生它的主機，權限 0600。`/etc/ros2_pqc/authority` 可以讓新主機加入，只有 root 能讀，
要備份，並建議放在操作站而不是機器人上。`/etc/ros2_pqc` 屬於 root，只有節點要讀的兩把私鑰屬於執行節點的使用者；該使用者由 `sudo` 自動判斷，或用 `--user` 指定。

## 不在防護範圍

- 群組成員之間的權限：每個成員都能使用所有一般 topic、service 與 action。被入侵的一台可以影響其他台的這些通訊。
- 主機被入侵，或同一使用者下的惡意程式。
- 只授權某人以 `sudo` 執行 `pqc_fleet`：它會載入該使用者的工作區，等於給予完整的 root 權限。請只讓管理者執行。
- 不載入工作區、也不載入 `env` 就啟動的程式。`check` 會找出本機正在執行的這類程式。
