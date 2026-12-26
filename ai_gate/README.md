# ai-gate：讓 AI 只能慢慢開機器人（原型）

一個指令把現成工具組成一道閘門，裝在 ROS 2 Jazzy 機器人上。AI 只能在速度上限內送移動指令、讀你列出的 topic，其他都被拒絕。

```
AI ──websocket──> rosbridge ──/agent/cmd_vel──> mcm-agent-interlock ──/cmd_vel──> 底盤
     只聽 127.0.0.1   只有這個 topic 的權限          限速、逾時停車、E-stop、紀錄      自己也要有逾時停車
```

沿用的工具：SROS2（誰能用哪個 topic）、[rosbridge](https://github.com/RobotWebTools/rosbridge_suite)（AI 的入口）、
[mcm-agent-interlock](https://pypi.org/project/mcm-agent-interlock/) 1.1.0（限速與停車）。這裡只補上安裝、權限與金鑰、啟動檢查和 security 檢查。
interlock 的程式碼沒有改，只是改用 rclpy 的單執行緒 executor 啟動：在 GitHub 的主機上，它原本的多執行緒 executor 會占用一個 CPU 核心的
50–90%，停車時間從約 0.5 秒拉長到最多 1.1 秒。rosbridge 也沒有改，啟動時加上每秒訊息數的上限。

**這是原型，不是安全認證的裝置。只在雲端用模擬底盤測過；實機、ARM、多台主機都未執行。機器人仍需要實體急停。**

## 安裝

需要 Ubuntu 24.04、ROS 2 Jazzy（在 `/opt/ros/jazzy`）、systemd。

```bash
sudo ./ai_gate/install.sh --max-linear 0.3 --max-angular 0.8      # 其他選項：ai-gate init --help
```

安裝後還有三步。它們要在你的機器人上做，無法自動代勞：

```bash
. /etc/ai-gate/robot.bash        # 1. 在這個 shell 啟動機器人的節點（驅動、感測器、導航、RViz）；節點程式不用改
sudo ai-gate base-test           # 2. 機器人會以 0.1 m/s 前進 2 秒，量它收不到指令時會不會自己停
sudo ai-gate start               # 3. 全部檢查通過才開放 AI 入口
```

底盤收 `TwistStamped` 時加 `--stamped`；訊息型別在自己的工作區時加 `--setup /path/to/install/setup.bash`。
設定在 `/etc/ai-gate/gate.toml`，改完執行 `sudo ai-gate apply`。權限一改就會換新金鑰，舊金鑰失效，機器人的節點要重新啟動。

## 讓 AI 使用

```bash
sudo ai-gate mcp                 # 印出 ros-mcp-server 的設定，以及要告訴 AI 的話
sudo ai-gate run -- COMMAND      # 用獨立帳號 ai-agent 執行 AI 程式
sudo ai-gate estop --reason ...  # 停住 AI；sudo ai-gate reset 解除
sudo ai-gate status              # 狀態與紀錄檔是否完整
```

**不要用你自己的帳號跑 AI。** 你的帳號能讀機器人的金鑰，用它跑的 AI 就能繞過閘門。

AI 在另一台電腦時，設 `ai.account = ""`，並用 SSH tunnel 連到 9090。rosbridge 沒有登入也沒有加密；若改成聽其他位址，
任何連得到的人都能在速度上限內移動機器人，檢查時會警告。

## 啟動檢查

`ai-gate check` 有任何一項失敗，入口就不開。入口每次啟動或重啟都會重做檢查。

| 檢查 | 為什麼 |
|---|---|
| 底盤收不到指令時會自己停（實際量過），而且還是同一個底盤 | 閘門或電腦當掉時，只剩底盤能停車 |
| 有受保護的底盤在聽，而且沒有任何機器人節點在保護之外執行 | 未受保護的底盤會直接聽 AI 的指令 |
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
```

CI（`.github/workflows/ai_gate.yml`）每次都在全新的 Ubuntu 24.04 主機上，照上面的方式安裝後執行三輪。
測試的安裝步驟先把 GitHub 映像裡任何人都能寫入的 `/opt` 等目錄改回 755；不改的話，檢查會拒絕啟動。

## 已知限制

- **interlock 停住不動（不是當掉）而底盤沒有逾時，機器人會一直走。** 測試裡有這一項，結果就是會繼續走。所以底盤逾時是必要條件。
- **interlock 當掉時，停車時間沒有保證。** 系統會啟動一個新程式補送零速度，但它要先連上底盤。測試中多數約 1 秒內停住，也量過 3.4 秒；
  主機忙碌時，曾有新程式 3 秒內沒連上底盤，補送就可能無效。能依靠的只有底盤自己的逾時，所以 `base-test` 沒通過就不開放。
- 只管速度指令。導航目標、手臂、service、action 一律不開放給 AI；人工核准也沒有。
- 不限制方向、位置和總距離。AI 可以用低速撞到東西，避障要由機器人自己負責。
- 入口開著時，如果有人在 `robot.bash` 之外重新啟動底盤，要到下次檢查才會發現。重啟機器人節點後請再執行 `sudo ai-gate start`。
- 透過乙太網路控制的馬達或手臂，檢查看不出來。AI 帳號若能連到控制器的 IP，就能繞過閘門。
- 入口每秒最多收 100 則訊息（全部連線合計），超過就切斷連線。除此之外不防阻斷服務：AI 可以占滿 CPU、網路或紀錄檔空間。
- 作業系統核心漏洞、root 被入侵、機器人帳號的金鑰被偷，都不在防護範圍。
- 下列情況沒有獨立腳本驗證，**未執行**：變形的大量訊息、開放後換成同名的底盤、檢查與開放之間的時間差、對 `ai-gate` 注入環境變數。
- 沒有和 `pqc_fleet` 一起測過；兩者用不同的金鑰，節點只能擇一。SROS2 不是後量子加密。
