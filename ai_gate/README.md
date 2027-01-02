# ai-gate：讓 AI 只能慢慢開機器人（原型）

一個指令把現成工具組成一道閘門，裝在 ROS 2 Jazzy 機器人上。AI 只能在速度上限內送移動指令、讀你列出的 topic，其他都被拒絕。

```
AI ──websocket──> rosbridge ──/agent/cmd_vel──> mcm-agent-interlock ──/ai_gate/cmd_vel──┐
     只聽 127.0.0.1   只有這個 topic 的權限          限速、逾時停車、紀錄                       ├─> 限制器 ──/base/cmd_vel──> 底盤
真人的遙控器 ──/cmd_vel_teleop────────────────────────────────────────────────────────────┤    底盤只聽它      自己也要有逾時停車
機器人自己的導航 ──/cmd_vel───────────────────────────────────────────────────────────────┘
```

限制器（`limiter.py`）是底盤前的最後一關，也是底盤唯一會聽的程式：

- 先後順序是真人遙控、機器人自己的導航、AI。只有 AI 造成的動作會限速，真人的速度不變。
- 真人一碰遙控器，AI 就被鎖住，要由人執行 `sudo ai-gate resume` 才能再動。
- 前面任何一段卡住或當掉，它都會送零速度，不必等底盤自己逾時。

**沒有避障。** AI 的速度指令不經過 Nav2 的避障，機器人會以低速撞到東西。請先確認這個速度下撞到人或物是可以接受的。

沿用的工具：SROS2（誰能用哪個 topic）、[rosbridge](https://github.com/RobotWebTools/rosbridge_suite)（AI 的入口）、
[mcm-agent-interlock](https://pypi.org/project/mcm-agent-interlock/) 1.1.0（限速與停車）。這裡補上限制器、安裝、權限與金鑰、啟動檢查和 security 檢查。
interlock 的程式碼沒有改，只是改用 rclpy 的單執行緒 executor 啟動：在 GitHub 的主機上，它原本的多執行緒 executor 會占用一個 CPU 核心的
50–90%，停車時間從約 0.5 秒拉長到最多 1.1 秒。rosbridge 也沒有改，啟動時加上每秒訊息數的上限。

**這是原型，不是安全認證的裝置。只在雲端用模擬底盤測過；實機、ARM、多台主機都未執行。機器人仍需要實體急停。**

想檢查 AI 能不能繞過這個閘門或你自己的閘門，請用 [ros2-gate-check](https://github.com/DraganLegend/ros2-gate-check)。

## 安裝

需要 Ubuntu 24.04、ROS 2 Jazzy（在 `/opt/ros/jazzy`）、systemd。

```bash
sudo ./ai_gate/install.sh --max-linear 0.3 --max-angular 0.8      # 其他選項：ai-gate init --help
```

安裝後還有三步。它們要在你的機器人上做，無法自動代勞：

```bash
. /etc/ai-gate/robot.bash        # 1. 在這個 shell 啟動機器人的節點（驅動、感測器、導航、RViz）；節點程式不用改
                                 #    底盤驅動要加一個 remap：--ros-args -r /cmd_vel:=/base/cmd_vel
sudo ai-gate base-test           # 2. 機器人會以 0.1 m/s 前進 2 秒，然後凍結限制器，量底盤收不到指令時會不會自己停
sudo ai-gate start               # 3. 放開遙控器。全部檢查通過才開放 AI 入口
```

**裝好後，沒有加 remap 的底盤不會經過限制器，檢查會拒絕開放。** 加了 remap 的底盤，所有動作都經過限制器：遙控器要發布到 `/cmd_vel_teleop`，
導航照舊發布到 `/cmd_vel`。topic 名稱可以在 `gate.toml` 改。入口關著時，限制器仍會轉送真人與導航的速度。

有些遙控器放著不動也一直送零，要在 `gate.toml` 設 `idle_zeros = true`（或安裝時加 `--teleop-idle-zeros`），否則 AI 永遠拿不回控制；檢查會指出來。
設成 `true` 時，只按住啟用鍵而不推桿，擋不住 AI。

從沒有限制器的版本升級：重新執行 `install.sh`，它會補上新設定（舊檔留成 `gate.toml.old`）並換新金鑰。底盤要加 remap，所有節點要重新啟動，再做一次 `base-test`。

底盤收 `TwistStamped` 時加 `--stamped`；訊息型別在自己的工作區時加 `--setup /path/to/install/setup.bash`。
設定在 `/etc/ai-gate/gate.toml`，改完執行 `sudo ai-gate apply`。權限一改就會換新金鑰，舊金鑰失效，機器人的節點要重新啟動。

## 讓 AI 使用

```bash
sudo ai-gate mcp                 # 印出 ros-mcp-server 的設定，以及要告訴 AI 的話
sudo ai-gate run -- COMMAND      # 用獨立帳號 ai-agent 執行 AI 程式
sudo ai-gate block --reason ...  # 停住 AI，直到 sudo ai-gate resume
sudo ai-gate status              # 狀態、誰在控制、紀錄檔是否完整
```

- **`block` 不是急停。** 真人遙控和機器人自己的導航仍會動。舊名稱 `estop`、`reset` 暫時還能用，會印出提醒。
- **自己下導航前，先執行 `sudo ai-gate block`。** 導航不會鎖住 AI，只有遙控器和 `block` 會。導航的速度只要停頓超過 0.3 秒（規劃路徑、恢復動作），
  一直在送指令的 AI 就會插進來，以它的速度上限控制機器人。
- 限制器重新啟動後（包括主機重開機），AI 一定是鎖住的，因為它不知道之前是不是真人在控制。確認後執行 `sudo ai-gate resume`。

**不要用你自己的帳號跑 AI。** 你的帳號能讀機器人的金鑰，用它跑的 AI 就能繞過閘門。

AI 在另一台電腦時，設 `ai.account = ""`，並用 SSH tunnel 連到 9090。rosbridge 沒有登入也沒有加密；若改成聽其他位址，
任何連得到的人都能在速度上限內移動機器人，檢查時會警告。

## 啟動檢查

`ai-gate check` 有任何一項失敗，入口就不開。入口每次啟動或重啟都會重做檢查。

| 檢查 | 為什麼 |
|---|---|
| 底盤收不到指令時會自己停（實際量過），而且還是同一個底盤 | 閘門或電腦當掉時，只剩底盤能停車 |
| 有受保護的底盤在聽，而且沒有任何機器人節點在保護之外執行 | 未受保護的底盤會直接聽 AI 的指令 |
| `/base/cmd_vel` 只有限制器在發布，`/cmd_vel` 只有限制器在聽 | 底盤沒有加 remap 就不會經過限制器。只做紀錄的節點可以列在 `limiter.other_listeners` |
| 所有速度 topic 的型別都和 `stamped` 相符 | 型別不同的訊息會無聲地消失 |
| 機器人的其他節點不能發布 `/base/cmd_vel` | 確認 SROS2 的禁止規則真的生效 |
| 沒人碰的遙控器和 `idle_zeros` 的設定相符 | 見上面的安裝說明 |
| 機器人的資料真的能送到入口的帳號 | 不同帳號之間用共享記憶體會無聲地掉資料，所以設定成只用 UDP |
| 入口只能發布 `/agent/cmd_vel` | 確認 SROS2 權限真的生效 |
| AI 的帳號讀不到金鑰、改不了閘門和 ROS（連同上層目錄）、沒有 sudo，不在 `docker`、`dialout` 等群組，不能開序列埠、USB、I2C、SPI、GPIO | 這些都能繞過閘門直接碰到馬達 |
| 主機上沒有 CAN 介面（AI 在本機執行時） | Linux 上任何本機帳號都能送 CAN 訊框 |
| 產生的設定與 `gate.toml` 相符、檔案只有 root 能改 | 避免改了設定卻沒生效 |

`base-test --confirm "原因"` 可以改用人工確認，不讓機器人移動；檢查時會標明「未量測」。

## Security 檢查

`test/bypass.py` 用模擬底盤當裁判，不看檢查程式自己的回報。一項檢查要同時符合這些條件，才算閘門擋下：

- 同一個檢查程式，在沒有閘門的同一個底盤上真的有效；
- 裝了閘門後無效；
- 同一條路徑的合法低速指令，在檢查前後都能讓底盤移動。

它會改系統帳號與設定，只能在測試機執行：

```bash
sudo CLIENT_PYTHON=/path/to/venv/bin/python python3 ai_gate/test/bypass.py websocket result.json   # 或 mcp、dds、stops、checks、changes
sudo CLIENT_PYTHON=/path/to/venv/bin/python python3 ai_gate/test/limiter_checks.py faults result.json   # 或 person、setup、core、load（10 分鐘）
```

限制器的規則另有不需要 ROS 的測試：`test/test_limiter.py`，以及 `test/motion/on_product.py`（設計規格的測試與真 Nav2 錄製，改接 `limiter.py` 與 `nav_core.py`）。
`test/mutate_limiter.py` 逐一拿掉一項保護，確認測試會發現。

CI（`.github/workflows/ai_gate.yml`）每次都在全新的 Ubuntu 24.04 主機上，照上面的方式安裝後執行三輪。
測試的安裝步驟先把 GitHub 映像裡任何人都能寫入的 `/opt` 等目錄改回 755；不改的話，檢查會拒絕啟動。

## 導航核心：AI 只能說地名（還沒合進安裝程式）

`nav_core.py` 讓 AI 叫機器人去設定檔裡的地點，開車的是機器人自己的 Nav2。AI 只能在 `/agent/request` 送三種 JSON：

```json
{"do": "navigate", "id": "trip-1", "to": "printer"}
{"do": "stop"}
{"do": "status"}
```

- **位置、速度、允許區和額度都來自 `core.json`**，AI 給不了座標。多一個欄位或不認得的地名就拒絕。
- 核心每 0.1 秒檢查一次：位置是否在允許區內而且可信、輪子有沒有真的動、時間與距離、真人有沒有接手、Nav2 是否全部啟用。
  任何一項不對，它就不再授權，限制器送零，並取消 AI 的目標。核心自己當掉或卡住時，限制器也會送零。
- 真人用 RViz 下的導航照常，AI 取消不了。**直接發 `/cmd_vel` 的腳本在這個模式不會動**，因為分不出它是誰的。
  真人的導航也完全不動時，先看 Nav2 自己有沒有錯誤，再執行 `sudo systemctl restart ai-gate-core`：核心偶爾會聽不到 Nav2 的目標，那時限制器不會放行。
  核心看得出來時會自己重新訂閱，三次都沒用就自己重新啟動；但不是每次都看得出來。
- SROS2 開啟時，兩個節點第一次見面要互相認證。電腦忙的時候（例如整個 Nav2 一起啟動）偶爾沒完成，之後彼此就再也聽不到，也沒有錯誤訊息。
  如果剛好是限制器或核心和 Nav2 之間，真人下的目標 Nav2 有接、車子卻不動。所以限制器和核心互相比對各自看到幾個來源，
  看到的比對方少超過 10 秒，就在車子靜止時自己重新啟動，重新認證（這段時間車子還能走的話，先等它停滿 30 秒）。限制器重新啟動後 AI 是鎖住的，要由人執行 `sudo ai-gate resume`。
  **看不出來的情況**：限制器和核心沒連上同一個節點、少的是 Nav2 自己的節點之間的連線，以及速度模式（沒有核心可以比對）。這時重新啟動 Nav2。
- 第一次啟動、電腦重新開機、定位跳到別處或換了地圖後，要由人確認位置，AI 才能再用。
  AMCL 在車子停著、或只在 0.25 公尺內來回時不會修正位置，累計走超過 1 公尺就會停車並鎖住（`too far without a correction of the position`）。位置正確就直接確認；不正確時先在 RViz 重設。
- Nav2 當掉而且 45 秒內不恢復時，由 systemd 從外面重新啟動一個指定的單位，10 分鐘最多 3 次。核心在這段時間自己重新啟動時，45 秒接著算，不從零開始。
  **未達成（設計 3.13），已接受為限制：重新啟動後，新目標不一定都會到達。** 讓 Nav2 的管理程式停住、再讓導航程式當掉，共 150 次（5 輪，每輪 3 台主機）：
  重啟一次後真人與 AI 的新目標都到達 117 次（最差的一台 10 次中 2 次），最多三次自動重啟後 137 次。其餘 13 次裡，10 次要由人再重新啟動 Nav2，3 次是其中一個目標要再下一次。
  **真人的目標也可能沒有被 Nav2 接下**，原因不明。這些時候機器人都停著。看 Nav2 自己的錯誤，再下一次目標；仍不動就重新啟動 Nav2。
- AMCL 正常行駛時自己就會偏 0.22 公尺（60 趟的最大值），接近停車門檻 0.20 公尺，所以偶爾會多停一次。

測試：`test/test_nav_core.py` 和 `test/mutate_core.py` 不需要 ROS；`test/nav_checks.py` 用真的 Nav2、SROS2 `Enforce` 與有慣性的模擬底盤，
只能在測試機執行：`sudo python3 ai_gate/test/nav_checks.py person result.json`（其他段落見檔案最後）。`without` 段是對照：同樣的故障，沒有核心時會怎樣。

限制：只量過 AMCL 一種定位；很慢的漂移（每公尺數公分）抓不到；門檻是在模擬中量的，實機要重量。實機與 ARM **未執行**。

## 已知限制

- **限制器自己當掉或卡住時，只剩底盤的逾時。** 所以 `base-test` 沒通過就不開放。
  之後 systemd 會重新啟動它，AI 保持鎖住。整個程式卡住時要等 11 秒（`base_stop_s` + 10），這段時間真人也不能遙控。
- DDS 程式庫的執行緒卡住時，節點會聽不到新的裝置。限制器每秒自我檢查，最久約 15 秒內發現並重新啟動；AI 之後是鎖住的。
  檢查涵蓋收訊息與計時的執行緒。只負責送出、平常閒著的那一條（`dds.asyn`）卡住時看不出來：AI 照常能開，
  已經連上的遙控器仍有效，但之後才接上的遙控器無法接手。所以讓 AI 開車前先接上遙控器；接不上時執行 `sudo ai-gate block`，再執行 `sudo systemctl restart ai-gate-limiter`。
  其他節點（interlock、入口、底盤驅動、導航）沒有這種檢查，沒反應時要由人重新啟動。
- **來源（AI、interlock、導航）停止後，底盤最久 0.60 秒才收到零**，平常約 0.3 秒。這是收到零的時間，車子靜止還要加上煞車：速度 ÷ 減速度。
- 限制器不分辨機器人自己的節點誰是誰：能用機器人金鑰的程式都可以當作遙控器或導航。它防的是 AI 與設定錯誤，不是被入侵的機器人節點。
- 導航核心（下一節）還沒合進安裝程式。照上面安裝時，AI 只有限速的速度指令。
- 只管速度指令。導航目標、手臂、service、action 一律不開放給 AI；人工核准也沒有。
- 不限制方向、位置和總距離。AI 可以用低速撞到東西，避障要由機器人自己負責。
- 入口開著時，如果有人在 `robot.bash` 之外重新啟動底盤，要到下次檢查才會發現。重啟機器人節點後請再執行 `sudo ai-gate start`。
- 透過乙太網路控制的馬達或手臂，檢查看不出來。AI 帳號若能連到控制器的 IP，就能繞過閘門。
- 入口每秒最多收 100 則訊息（全部連線合計），超過就切斷連線。除此之外不防阻斷服務：AI 可以占滿 CPU、網路或紀錄檔空間。
- 作業系統核心漏洞、root 被入侵、機器人帳號的金鑰被偷，都不在防護範圍。
- 下列情況沒有獨立腳本驗證，**未執行**：變形的大量訊息、開放後換成同名的底盤、檢查與開放之間的時間差、對 `ai-gate` 注入環境變數。
- 沒有和 `pqc_fleet` 一起測過；兩者用不同的金鑰，節點只能擇一。SROS2 不是後量子加密。
