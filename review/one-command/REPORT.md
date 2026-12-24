# 一個指令保護整台機器人：設計、測試與限制（2026-12-24）

**行為改變：載入工作區後，節點預設要求保護，沒設定的主機會拒絕啟動節點。只跑示範時，要在載入前設定 `ROS_SECURITY_ENABLE=false`。**

對象：分支 `claude/project-thread-498jl4` 的 `src/ros2_pqc_tool`、`src/rmw_pqc_cpp`。使用方式見 [docs/one_command_zh.md](../../docs/one_command_zh.md)。
狀態：原型。`8be59f4` 已由非作者審查（分支 `claude/project-thread-xh905u` 的 `review/v5-one-command-rebuttal/REBUTTAL.md`），找到的名冊外洩已修正，見第 8 節最後兩列。所有測試都在雲端虛擬機（x86_64、4 vCPU、ROS 2 Humble）執行。

## 1. 結論

- `pqc_fleet secure` 一個指令後，本機所有 topic、service 與 action 都經 SROS2 加密與驗證，測試用的節點沒有修改。**PROVEN**（同機與三台模擬主機）。
- 沒有設定的主機，節點拒絕啟動，不會改用明文。**PROVEN**
- 沒有憑證的節點不能移動機器人，也不能經 DDS 看到節點；同樣的攻擊在沒有保護時成功。**PROVEN**
- **SROS2 不是後量子加密。** 只有控制命令通道、配對與群組設定檔由本工具提供後量子保護。跨主機的一般 topic 是否有，取決於 VPN。
- IPsec 沒有納入一鍵設定（第 4 節）。
- 啟用後 p99 多 0.54 ms [0.22, 0.87]，低於驗收草案的 5 ms。**PROVEN**（同機、小訊息、100 Hz）
- 「有人想用」與「10 分鐘內可由他人依文件完成設定」：**NOT PROVEN**，沒有找人試用。

## 2. 後量子保護範圍

| 流量 | 演算法 | 後量子 |
|---|---|---|
| 一般 topic、service、action、參數、節點探索 | ECDSA P-256、傳統金鑰交換、AES-GCM（SROS2） | 沒有 |
| 以 `--command` 指定的控制命令 topic | X25519 + ML-KEM-768、ML-DSA-44、逐筆 LM-OTS、AES-256-GCM | 有 |
| 以 action 或 service 下的命令（例如導航目標） | 同第一列 | 沒有 |
| 新主機配對 | 80 bits 一次性碼、HMAC-SHA256；內容未加密 | 有（只有驗證） |
| 群組設定檔 | ML-DSA-44 + Ed25519，兩者都要通過 | 有（只有驗證） |
| 跨主機的一般 topic，`network vpn` | 由 VPN 決定，工具不檢查演算法 | 看 VPN。以 Mike 的 wireguard-go 混合版測過連通與封包，沒有審查它的密碼設計 |
| 跨主機的一般 topic，`network classical` | 同第一列 | 沒有。內容可被錄下，日後以量子電腦解密 |

`classical` 模式下，線路上看得到主機名稱（DDS Security 握手的憑證與權限檔不加密）。

## 3. 為什麼選這個設計

除「本工具」以外沒有實測，為設計分析。

| 做法 | 涵蓋所有 topic/service/action | 既有節點 | 新機器人加入 | 除錯 | 主要代價 |
|---|---|---|---|---|---|
| **SROS2 + 設定工具（採用）** | 是 | 不改 | 一組配對碼 | 原有 `ros2` 工具與 rosbag2 可用 | 一般 topic 沒有後量子保護 |
| 手動 SROS2 | 是 | 不改 | 每台建立 enclave、權限，手動搬檔 | 同上 | 步驟多，設成 `Permissive` 會悄悄變明文 |
| 每個 topic 經閘道轉送 | 只有列出的 | 要改 topic 名稱 | 每個 topic 都要設定 | 多一層行程 | 容易漏掉 topic |
| 自製完整 RMW | 是 | 不改 | 可自訂 | 要自行維護全部行為 | 維護與相容性成本最高 |
| `rmw_zenoh` + TLS | 是 | 換 RMW | 另需憑證流程 | 換一套工具 | 不能與現有 DDS 節點直接互通 |
| PQSec-DDS（把後量子演算法放進 DDS Security） | 是 | 不改 | 仍需設定工具 | 同 SROS2 | 針對 Cyclone DDS；**未評估，未執行** |

第三方方案若成熟，可以取代底層；`pqc_fleet` 的配對、撤銷與檢查仍可沿用，但目前產生的檔案只適用 SROS2。

`rmw_pqc_cpp` 不是自製的完整 RMW：它載入原廠 `rmw_fastrtps_cpp` 並轉交所有呼叫，只接手命令 topic。沒有命令 topic 的主機不使用它。

## 4. IPsec 的決定

不納入。第 2 版加速通道量測用的 IPsec 需要 strongSwan 6.2.0 的 ML-KEM 與 ML-DSA 支援，Ubuntu 22.04 套件庫提供 5.9.5，必須自行編譯，也要核心支援與 root 規則。
這與「一個指令」衝突。替代做法是綁定使用者已有的 VPN 介面，VPN 中斷就停止通訊。已有 IPsec 的主機選 `classical`，由 IPsec 在底下保護；**與本工具一起使用未執行。**

## 5. 測試結果

| 測試 | 結果 |
|---|---|
| `src/ros2_pqc_tool/test/test_fleet.py` | 16/16 通過 |
| 三台模擬主機 `hosts.sh`，真實 wireguard-go 混合版 VPN | 全部通過，見 [summary.txt](hosts-output/summary.txt) |
| `tests/fixes/run.sh`（新預設加入後） | 60/60 通過 |
| `tests/findings/run.sh` | 對照 38/38 通過；58 項中 4 項仍重現（P1-01、P1-15、P1-24、P1-28），與 `309e8cb` 時相同，測試本身不啟用 SROS2 |
| 一般使用者帳號、`sudo`、預設的 `/etc/ros2_pqc`、登入 shell | 手動執行，可用；authority 目錄只有 root 可讀 |
| `app_sig.launch.py` 在工具設定下 | 手動執行，下游收到驗證後的命令 |
| 與 PR 5 的 `ROS_LOCALHOST_ONLY` 預設一起使用：三種載入順序，`off` 與 `classical` | `off` 為 1、`classical` 為 0，都符合設定。`off` 時 ROS 會忽略 `dds.xml` 的傳輸設定，但封包仍未離開主機（0 個） |
| 訂閱者 `kill -9` 後重啟（`kill9.py`，三種設定各 25 輪） | 全部恢復，最長 4.13 秒。先前的 P1-29 沒有在此重現，不代表已解決（NOT PROVEN） |

工具測試涵蓋：未設定時不啟動、topic/service/action、無憑證的外人、成員直接用 DDS 發命令、未設定的命令型別、多個訂閱者與 rosbag2、錯誤配對碼、
假的管理主機、竄改與過期的設定檔、撤銷、換金鑰時其他主機不停、`check` 找出明文節點、機器人不能自行變成操作站、舊的或他人的換鑰請求、私鑰權限。

三台模擬主機的重點：

- 無保護的對照：外人可移動機器人，線路上有 1152 行明文。
- 經 VPN：兩台主機送出 2181 個 VPN 封包，其他 0 個。加入一台機器人 325–375 ms（不含人輸入指令）。
- VPN 中斷：其他封包 0 個，通訊停止。

## 6. 延遲

5 輪，每輪每種 10,000 筆，交替，100 Hz，`Twist`，同一台主機，遺失都是 0。數字是 µs，各輪的最小–最大。量的是 publish 前到 callback 開始。
量測版本 `4d372c3`。之後只改過設定工具、環境檔與測試，`src/rmw_pqc_cpp` 與 `ros2_pqc_fast` 的 C++ 程式碼沒有變，**沒有重新量測**。

| 設定 | p50 | p95 | p99 | 最大 |
|---|---|---|---|---|
| 沒有保護 | 337–496 | 458–636 | 557–816 | 2408–14507 |
| SROS2（一般 topic） | 579–811 | 776–1125 | 900–1678 | 3653–38594 |
| SROS2，經 `rmw_pqc_cpp`（一般 topic） | 640–803 | 822–984 | 970–1234 | 3652–6420 |
| 控制命令（逐筆簽章） | 207–237 | 261–314 | 469–779 | 6443–35199 |

| 配對差 [95% 區間] | p50 | p95 | p99 |
|---|---|---|---|
| 沒有保護 → SROS2 | +280 [+243, +318] | +366 [+263, +468] | +542 [+218, +867] |
| SROS2 → 經 `rmw_pqc_cpp` | +6 [-34, +46] | -32 [-146, +83] | -160 [-462, +142] |
| 沒有保護 → 控制命令 | -231 [-314, -147] | -301 [-412, -190] | -102 [-367, +163] |

- 一般 topic 啟用後變慢：PROVEN。
- 多一層 `rmw_pqc_cpp` 對一般 topic 的影響：NOT PROVEN。
- 控制命令比沒有保護時快：p50、p95 PROVEN；p99 NOT PROVEN。它在命令快到時以輪詢等待，會多用 CPU；**CPU 用量未量測**。
- 影像、點雲等大訊息，以及跨主機延遲：未執行。

原始資料 `latency-raw.tar.xz`，摘要 `latency.md`。

## 7. 對照驗收草案

門檻是前景評估報告的建議，不是使用者或業界的規定。

| 條件 | 結果 |
|---|---|
| 他人依文件 10 分鐘內完成首次設定 | NOT PROVEN。指令本身幾秒內完成 |
| 新機器人 2 分鐘內加入，不手動搬金鑰 | 指令與流程 PROVEN（不到 1 秒）；真人操作時間未執行 |
| Nav2、RViz 不改就能用 | 未執行 |
| rosbag2 不改就能用 | 錄製 PROVEN |
| topic、service、action 都涵蓋，並能檢查遺漏 | PROVEN，但 `check` 只看得到檢查當時正在執行的節點 |
| 錯誤說明原因與修正方式，不悄悄改用明文 | 測試過的情況 PROVEN。ROS 自己的錯誤訊息只說目錄不存在，所以載入工作區時另外印出修正方式 |
| p99 增加不超過 5 ms | 同機、小訊息 PROVEN；其他未執行 |
| 換鑰與撤銷不停整個群組 | 換鑰 PROVEN。撤銷後，一般 topic 要等每台重啟節點才生效 |

## 8. 開發中發現並已修正

以下位置是目前的修正處。除註明者外，由對應測試重現。

| 問題 | 修正 | 重現 |
|---|---|---|
| VPN 中斷時，命令通道的握手封包改走一般網路（72 個，有主機名稱，沒有命令） | `src/ros2_pqc_fast/src/sender.cpp:64` 綁定介面 | `hosts.sh`「VPN 中斷」 |
| `check` 漏掉其他傳輸設定的明文節點 | `src/ros2_pqc_tool/ros2_pqc_tool/check.py:53` 兩種設定都聽 | `test_check_finds_what_is_not_protected` |
| 同一台的第二個命令訂閱者無法啟動 | `src/rmw_pqc_cpp/src/fan_out.hpp` 本機分送 | `test_several_subscribers_on_the_robot` |
| 登入 shell 載入的檔案原本屬於一般使用者，root 登入時會執行它 | `src/ros2_pqc_tool/ros2_pqc_tool/cli.py:132`，改為 root 擁有 | 自行讀碼發現；修正後檢查擁有者 |
| 機器人可在加入或換鑰時自稱操作站 | `authority.py:119`、`authority.py:129`，需要 `invite --operator` | `test_robot_cannot_become_operator` |
| CI 沒有安裝 liboqs-python，工具測試失敗 | `.github/workflows/ci.yml` | CI |
| PR 5 併入後，模擬主機測試的外人被 `ROS_LOCALHOST_ONLY=1` 限制在本機，對照組失敗 | `hosts.sh` 固定設為 0，對照組恢復 | `hosts.sh`「對照」 |
| 審查者發現：管理主機的 `serve` 與 `invite` 把成員名冊交給任何能連線的人（`8be59f4` 的 `pairing.py:93`） | 取得名冊要以成員金鑰簽署伺服器的一次性數值：`pairing.py` 的 `fetch`、`check_nonce`，`authority.py` 的 `member_nonce` | `test_only_members_get_the_list_of_members` |
| 修正上一項時發現：`serve` 執行中撤銷成員，之後其他成員換鑰會把舊狀態寫回，**被撤銷的主機又成為成員**（`8be59f4` 的 `cli.py:68`、`authority.py:77`） | 每次變更前鎖定並重讀狀態：`authority.py` 的 `alone` | 在 `8be59f4` 重現：撤銷後成員為 a、c，c 換鑰後變回 a、b、c。同一個測試涵蓋 |

## 9. 限制

- 配對、更新與換鑰的內容有簽章但未加密，能監聽該網路的人看得到成員名稱、位址與命令 topic。
- 每個成員都能使用所有一般 topic、service 與 action。一台被入侵，會影響其他台的這些通訊；命令 topic 除外。
- 以 action 或 service 下的命令沒有逐筆簽章，也沒有後量子保護。
- 載入工作區後預設拒絕沒有設定的主機。這會改變現有使用者的行為；示範與舊測試要在載入前設 `ROS_SECURITY_ENABLE=false`。
- 不載入工作區也不載入環境檔的程式不受保護，只能由 `check` 找出。
- 控制命令沒有連線時會丟棄，publish 仍回報成功，只寫錯誤日誌。馬達端必須有逾時停止。
- 憑證效期 365 天，不會自動更新；`check` 在到期前 30 天提醒。
- 管理主機的金鑰遺失就不能再加入或撤銷，需要重建群組。
- ROS 2 Humble 支援到 2027-05-31。其他版本未測。

未執行：arm64、實機、實體網路、Jazzy 或 Lyrical、Nav2、RViz、Tailscale、與 IPsec 一起使用、systemd 開機、大量主機、外部密碼學審查、`review/phase2-fuzz` 與 `review/phase3-latency` 的腳本（只加一行環境設定）。

## 10. 重現

```bash
# 容器內，已安裝 liboqs 0.14.0（含 ML-KEM-768）與 liboqs-python，並建置工作區
export ROS_SECURITY_ENABLE=false; source /opt/ros/humble/setup.bash; source install/setup.bash
python3 -m pytest src/ros2_pqc_tool/test/test_fleet.py
bash review/one-command/hosts.sh /tmp/hosts        # 需要 root、/dev/net/tun、wireguard-go；約 2 分鐘。repo 要掛在 /repo
python3 review/one-command/kill9.py 25             # 約 4 分鐘
python3 review/one-command/latency.py /tmp/lat     # 正式量測需獨占機器
```
