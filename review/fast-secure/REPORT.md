# 低延遲後量子安全通道：實作與量測報告

- 日期：2026-12-24。套件 `src/ros2_pqc_fast`，使用說明見 [docs/fast_channel_zh.md](../../docs/fast_channel_zh.md)。
- 對照的現有版：signer/verifier 產品程式碼 `1ded93d`（預設參數，SROS2 未啟用）。之後的 `309e8cb` 已併入本分支，但**沒有**對它量測加速倍率。
- 加速版：第一次正式量測 `6c63aa4`，第二次 `58f9364`。
- 用語：PROVEN 有實際輸出；NOT PROVEN 證據不足；未執行 沒有做。
- 「50 倍 PROVEN」的條件：每輪倍率的幾何平均，其 95% 區間**下限**不低於 50。

## 1. 結論

量的是單程延遲：從操作端呼叫 publish 之前，到機器人端 callback 開始執行。100 Hz，`Twist`，同一台雲端主機，5 輪交替，每輪每版 10,000 筆。

| 情境（C++ 節點） | 現有版 p50 | 加速版 p50 | p50 倍率 [95%] | p95 倍率 [95%] | p99 倍率 [95%] | 50 倍 |
|---|---|---|---|---|---|---|
| 同機，預設設定 | 2.5–3.1 ms | 21–26 µs | 119 [106, 134] | 89 [63, 127] | 25 [17, 36] | p50、p95 PROVEN；**p99 未達** |
| 同機，`wait: spin` | 2.5–3.1 ms | 12–21 µs | 183 [142, 235] | 113 [82, 157] | 74 [35, 156] | p50、p95 PROVEN；p99 NOT PROVEN |
| 同機，不規則間隔，預設設定 | 2.5–3.2 ms | 166–205 µs | 16 [15, 17] | 13 [12, 14] | 11 [9, 15] | **未達** |
| 同機，不規則間隔，`wait: spin` | 2.5–3.2 ms | 8–17 µs | 247 [172, 353] | 156 [114, 215] | 87 [63, 119] | 三項 PROVEN（每輪 3,000 筆） |
| 網路路徑，現有版經隧道，加速版**不經隧道**，`spin` | 2.5–3.2 ms | 17–28 µs | 132 [115, 152] | 78 [66, 93] | 65 [55, 78] | 三項 PROVEN |
| 同上，預設設定 | 2.7–3.4 ms | 51–75 µs | 50 [35, 71] | 43 [30, 62] | 23 [16, 31] | NOT PROVEN |
| 網路路徑，兩版都經 wireguard-go 隧道 | 2.7–3.4 ms | 338–476 µs | **7.3 [5.6, 9.5]** | 6.4 [5.2, 8.0] | 6.0 [4.3, 8.2] | **未達** |
| 同機 Python 對現有版 Python，預設設定 | 2.8–3.6 ms | 53–67 µs | 54 [48, 61] | 44 [36, 53] | 17 [14, 21] | NOT PROVEN |

- 「網路路徑」是同一台主機的兩個 network namespace 以 veth 相連，**不含實體網路延遲**。實際跨機時，網路延遲會加在兩版上，倍率會明顯變小。兩台實機：未執行。
- 不經隧道的兩列不是單純的程式比較：現有版只簽章不加密，需要隧道才有保密；加速版本身已加密，所以省掉隧道。同一條路徑（兩版都經隧道）是 7.3 倍。
- 遺失為 0：兩次正式量測的所有條件、所有輪次。
- 最大值受主機停頓影響，兩版都有數十毫秒的個案，不做倍率裁決。

### CPU 用量

每輪約 103 秒、100 Hz，各程序合計的 CPU 秒數（第二次量測）：

| 版本 | 操作端 | 機器人端 | signer | verifier | 合計 |
|---|---|---|---|---|---|
| 現有版 C++ | 1.6–2.0 | 2.0–2.5 | 15–18 | 13–16 | 約 31–39 |
| 加速版，預設 | 14–17 | 15–18 | 無 | 無 | 約 28–35 |
| 加速版，`spin` | 103 | 102 | 無 | 無 | 約 205，**兩端各占滿一顆** |

加速版的 CPU 用在等待下一筆命令時的輪詢，不是密碼運算。

## 2. 時間花在哪裡

| 段落 | 做法 | 說明 |
|---|---|---|
| 四次行程間傳輸與喚醒（操作端、signer、verifier、接收端） | 合成一次直接傳送 | 開發期測得這台主機喚醒一個睡眠的執行緒約 130–180 µs（單輪，非正式） |
| rclpy executor 與 Python 處理 | 熱路徑改為 C++，callback 不經 executor | |
| 每筆 ML-DSA-44 簽章與驗證 | 握手時做一次，之後每筆 AES-256-GCM | 封裝在熱快取下不到 1 µs；閒置 10 ms 後約 20 µs（單輪，非正式） |
| 執行緒喚醒 | 依命令週期，在預計到達前輪詢 | 不規則命令沒有這個好處，所以只剩約 16 倍 |
| 冷快取 | 輪詢時用一次性金鑰演練加解密路徑 | |
| wireguard-go 隧道 | 未改 | 使用者空間行程的多次喚醒，使 p50 增加約 0.3–0.4 ms |

各輪迭代：

1. 單一握手加 AEAD，共享記憶體：p50 約 141 µs。瓶頸是喚醒與冷快取。
2. 預測輪詢、演練、固定 48 bytes 編碼、傳送輔助執行緒：單輪 p50 11.5 µs。Python 改用原生擴充。
3. 修正非作者攻擊的 17 項發現後，第一次正式量測：p50 119 倍、p99 21 倍。預測器容許約 1% 的命令落在輪詢之外，p99 剛好落在邊界。
4. 改為約 1/500，並在預計時間之後多等一會：第二次正式量測 p99 25 倍。兩次不是交替量測，**這項改動的效果 NOT PROVEN**。
   追蹤 3,000 筆時，輪詢落空只剩約 0.3%，其餘慢的命令發生在輪詢期間，與虛擬機停頓的樣子相符（推論，未直接量測）。

下一個瓶頸：隧道的喚醒延遲，以及預設模式下不規則命令的執行緒喚醒。

## 3. 架構比較

| 方案 | 判斷 | 依據 |
|---|---|---|
| 既有節點改寫成 C++/Rust，仍逐筆簽章 | 不選 | 沒有加密的單一 topic 傳輸，單輪 p50 已是 325 µs，約 7 倍；再加兩個節點只會更慢 |
| 共享記憶體 DDS | 不選為主要手段 | 上面的 325 µs 就是同機預設傳輸，瓶頸是喚醒 |
| DDS Security / SROS2 | 可並用，不當主要方案 | 保護所有 topic，但[規格 1.2](https://www.omg.org/spec/DDS-SECURITY/1.2/About-DDS-SECURITY) 頁面未見後量子演算法；Fast DDS 等廠商的非標準支援未查證 |
| 只靠 wireguard-go hybrid PQC | 不足以單獨使用 | 只保護主機之間，不分辨同機程式、topic 或命令時效；隧道本身約 0.3–0.4 ms |
| 自訂 RMW | 下一步候選 | 能讓所有 topic 預設受保護，但工程量大。未執行 |
| **應用層 session 通道（本次實作）** | 採用 | 保護到程式與 topic，同機、跨機相同，可疊加隧道 |

### 與 WireGuard 的關係

- 上游 WireGuard 沒有正式的後量子握手。查得的做法包括 [Tailscale 的混合 ML-KEM-768 握手](https://tailscale.com/blog/pqc-key-exchange)、
  [Rosenpass](https://www.github.com/rosenpass/rosenpass/releases) 注入 PSK，以及 [IETF 個人草案](https://datatracker.ietf.org/doc/html/draft-liu-iotops-pqc-wireguard-01)。
- 量測使用 `DraganLegend/wireguard-go` 分支 `feature-mlkem`（`4191091`）。本次只讀取與執行，沒有修改。
- 閱讀該分支時看到四點，**都只有讀碼，沒有重現，NOT PROVEN**：
  1. `device/noise-protocol.go:641` 附近：對端回應傳統長度的訊息時會直接接受，與 README 說會失敗不同，等於可能靜默失去後量子保護。
  2. `:536`、`:690`：ML-KEM 秘密蓋掉使用者設定的 `presharedKey`，而且寫入時沒有持鎖。
  3. Encapsulate、Decapsulate 失敗時只印出訊息，之後以全零 PSK 繼續。
  4. `:632`：留有除錯用的 `fmt.Printf`。

## 4. 安全性質的變化

完整表格見 [docs/fast_channel_zh.md](../../docs/fast_channel_zh.md#與簽章管線的差別)。

| 保護 | 變化 |
|---|---|
| 簽章 | 逐筆簽章改為握手雙向簽章加每筆 AEAD。**不可否認性變弱**：批次簽章在執行後約 1 秒才到，最多約 5 秒沒有證據 |
| 重放 | session 計數器。重啟後舊命令無法解開 |
| TTL | 保留，改用握手量到的時鐘上界，不需兩端對時 |
| 每台機器人的身分 | 加強：操作端也驗證機器人，命令綁定單一接收端 |
| 保密、前向保密 | 新增 |

### 非作者攻擊

由沒有參與實作的 agent 攻擊並複驗。它與作者同屬一個討論串啟動，**不是外部審查**。共 17 項（4 高、5 中，其餘低），`da380ac` 修正。
發現 1–14 與 16 複驗已修好；15、17 屬文件說明。

| # | 嚴重度 | 發現 | 重現方式（測試或做法） | 複驗 |
|---|---|---|---|---|
| 1 | 高 | 兩端閘道共用同一個 topic 時形成迴圈 | 兩端 `plain_topic` 相同，發佈 1 筆，原本約 48,000 筆 | 1 筆 |
| 2 | 高 | `fork()` 後 nonce 重複 | 子行程呼叫 `send()` | 丟出例外 |
| 3 | 高 | 撤銷的機器人金鑰仍可在握手中途完成連線 | 握手期間撤銷，原本 5/7 | 0/7 |
| 4 | 高 | 垃圾封包洪水使 `receive()` 逾時失效 | 約 200 萬 pps，原本 2.8 秒 | 0.021 秒 |
| 5 | 中 | 一個延遲的 RESPONSE 使整個 session 的命令過期 | 延遲 470 ms | 200/200 接受 |
| 6 | 中 | 偽造 INIT 洪水阻擋新連線 | 1 萬、4 萬 pps，原本最久 11 秒 | 立即連線 |
| 7 | 中 | 複製 AUTH 使握手停住 | 由另一個 port 重送 | 不受影響 |
| 8 | 中 | Python `close()` 與 `receive()` 並行時 use-after-free | ASan 下重複開關 | 無錯誤 |
| 9 | 中 | 證據檔寫入失敗時無聲遺失 | `audit_log: /dev/full` | 關閉 session |
| 10–14、16 | 低 | 共享記憶體破壞、大小訊息混用、session 堆積、日誌注入、設定檔權限、整數溢位 | 見 `src/ros2_pqc_fast/test/test_channel.py` 與惡意對端程式 | 已修 |

複驗另發現 N1（低）：共享記憶體上超過 1984 bytes 的內容會丟出例外，已寫入文件。`58f9364` 的輪詢參數改動沒有再做攻擊複驗。

### 量測後發現並修正的問題

共享記憶體區段的隨機識別碼若以空白字元開頭（6/256，約 2.3%），操作端會解析失敗，該 session 靜默改走 UDP。安全不受影響，只是變慢。
原因在 `src/ros2_pqc_fast/src/ring.cpp` 的 `Ring::attach`。修正前 `test_same_host_always_uses_shared_memory` 失敗，修正後連續 200 次都使用共享記憶體。
已核對兩次正式量測的日誌：標為 shm 的 C++ 條件每一輪都使用共享記憶體，數據不受影響。Python 條件的程式沒有印出傳輸方式，無法由日誌確認。

### 測試

`src/ros2_pqc_fast/test/test_channel.py` 共 60 項。併入 `309e8cb` 後完整執行一次：58 項通過、1 項失敗，失敗原因就是上面的問題；修正後重跑該項與新增的一項，都通過。

## 5. 一對多

目前**支援一個操作端對多台機器人，但沒有「一次送給整個群組」的功能**。

| 問題 | 做法 |
|---|---|
| 怎麼區分機器人 | 每台有自己的 `source_id` 與金鑰，操作端為每台設一個 topic，例如 `/robot_1/cmd_vel`、`/robot_2/cmd_vel`，各自一個 session |
| 怎麼區分群組 | 同群組使用相同 `scope`，例如 `/fleet_a`。不同 scope 的握手會被拒絕 |
| 命令被導向同群組的另一台 | 拒絕。握手綁定接收端身分與 topic，這點比現有版共用 `command_scope` 嚴格 |

PROVEN：`test_one_commander_drives_two_robots_of_a_group`，兩台各 20 筆只到各自的機器人，導向錯誤的一台時不能連線也不能送出。

缺少的部分：

1. 群組送出。現在要由程式對每台各呼叫一次 `publish()`，加密與傳送次數隨台數增加。
2. 每台的輔助執行緒都會輪詢。台數多時操作端應改用 `wait: block`，單筆延遲會升到百微秒級。3 台以上的延遲與 CPU：未執行。
3. 一個操作端設定檔只有一個 `scope`，管理多個群組要用多份設定檔。
4. 機器人名單要手動設定，沒有自動加入。

整理版的 `robot_id` 與這裡的 `source_id` 是兩個設定，沒有自動對應。

## 6. 「預設使用」做到哪裡

- 沒有設定金鑰就拒絕啟動，沒有不加密的選項。PROVEN（測試）。
- 載入工作區後 `ROS_LOCALHOST_ONLY` 預設為 1，明文 topic 不離開本機。**副作用：其他主機的 RViz 等工具看不到 topic**，可自行覆寫。
- 提供閘道、launch 與 systemd 範本。systemd 只通過語法檢查，**實際開機啟動：未執行**。
- 只保護設定在 `channels` 的 topic。其他 topic、service、action 不會自動加密，因此還不是整台機器人的預設通訊。

## 7. 限制

- 單一雲端主機：Intel Xeon 2.10 GHz、4 vCPU、x86_64、15 GiB、KVM。arm64、實體網路、實機、其他 DDS：未執行。
- 閘道模式的延遲：未執行，會多兩次一般 topic 傳輸，倍率會低很多。
- 沒有外部密碼學審查或形式驗證。liboqs 專案建議不要用於正式環境。
- callback 在通道自己的執行緒執行，共用資料要自行加鎖。
- 20 Hz 與首筆命令的正式量測：未執行。

## 8. 重現

```bash
docker build -t ros2-pqc-fast:humble -f review/fast-secure/Dockerfile .       # 基底映像說明見檔案內
# 容器內，工作區已建置並載入，主機沒有其他工作
python3 review/fast-secure/measure.py OUT --rounds 5 --count 10000 --rate 100 \
  --only existing_cpp existing_py fast_shm_cpp fast_shm_py fast_udp_cpp spin_shm_cpp
JITTER=0.8 python3 review/fast-secure/measure.py OUT2 --rounds 5 --count 3000 --only existing_cpp fast_shm_cpp fast_udp_cpp spin_shm_cpp
bash review/fast-secure/wg_setup.sh     # 需要 NET_ADMIN、SYS_ADMIN、/dev/net/tun
python3 review/fast-secure/measure.py OUT3 --only wg_existing_cpp wg_fast_cpp wire_fast_cpp
python3 review/fast-secure/measure.py OUT4 --only wg_existing_cpp wire_spin_cpp
python3 review/fast-secure/analyze.py OUT existing_cpp existing_py
```

每輪的 p50、p95、p99、max、時間與負載：[第一次](raw/run1.md)、[第二次](raw/run2.md)。逐筆數據：`raw/raw.tar.xz`（不含金鑰與設定）。
兩次正式量測都保留，沒有剔除任何一輪。`wire_spin_cpp` 是看過前面結果後才加的條件。
