# ros2-pqc-secure-comm

語言：
[English](README.md) | [繁體中文](README_zh.md)

![CI](https://github.com/DraganLegend/ros2-pqc-secure-comm/actions/workflows/ci.yml/badge.svg)
![ROS 2](https://img.shields.io/badge/ROS%202-Humble-blue)
![Python](https://img.shields.io/badge/Python-3.x-blue)
![License](https://img.shields.io/badge/License-Apache--2.0-green)

## 🔐 專案概述

一個 ROS 2 應用層安全通訊 pipeline，使用 post-quantum signature
（ML-DSA-44）保護控制命令。

這個專案確保：

- 命令完整性（SHA-256 digest）
- 來源真實性（ML-DSA signature）
- 重送防護（sequence window）
- 過期控制（TTL validation）
- 可量測延遲（benchmark CSV）

它運作在應用層，不取代 DDS-Security 或 SROS2。

本專案有兩種保護命令的方式，可以並存：

| | 簽章管線 | 低延遲通道（`ros2_pqc_fast`） |
|---|---|---|
| 路徑 | raw → signer → signed → verifier → verified | 操作端 → 機器人，直接傳送 |
| 命令執行前驗證的簽章 | 逐筆 ML-DSA-44 | 逐筆一次性簽章，金鑰由 ML-DSA-44 認證 |
| 內容加密 | 無 | AES-256-GCM，金鑰來自 X25519 + ML-KEM-768 |
| 跨主機的第二層 | 不包含 | 核心 IPsec，需另外設定 |
| 啟用方式 | launch 檔與示範金鑰 | 需手動設定金鑰與 topic，設定前不會保護任何命令 |

低延遲通道的設定方式與限制：[使用說明](docs/fast_channel_zh.md)。

### 保護整台機器人：`pqc_fleet`（原型）

`pqc_fleet secure --name robot_1` 一個指令就讓本機所有 topic、service 與 action 改用 SROS2（DDS Security），既有節點不改程式；
控制命令可另外走低延遲通道。**SROS2 不是後量子加密**，哪些流量有後量子保護見[使用說明](docs/one_command_zh.md)。

**載入工作區後，沒設定的主機會拒絕啟動節點。** 只跑示範或 benchmark 時，在載入前設定 `export ROS_SECURITY_ENABLE=false`。

## 🏗 系統架構

![architecture](docs/architecture.png)

圖中是簽章管線。低延遲通道見[加速版架構](docs/architecture_fast_zh.md)。

## 📊 效能測試結果

### 低延遲通道（雲端量測，2026-12-24）

量的是單程延遲：從呼叫 `publish` 之前，到機器人端 callback 開始執行。對照的是簽章管線。

| 情境，預設設定 | 簽章管線 p50 | 低延遲通道 p50 | p50 倍率 [95% 區間] | p99 倍率 [95% 區間] | 50 倍目標 |
|---|---|---|---|---|---|
| 同主機，固定頻率 | 2.4–2.8 ms | 32–40 µs | 72 [62, 83] | 40 [24, 67] | p50 PROVEN，p99 NOT PROVEN |
| 同主機，不規則間隔 | 2.5–3.0 ms | 178–227 µs | 14 [12, 16] | 11 [10, 13] | 未達 |
| 跨主機，兩層都啟用 | 1.1–1.4 ms | 64–71 µs | 18 [16, 20] | 12 [10, 15] | 未達 |

PROVEN 表示 95% 區間的下限不低於 50 倍；NOT PROVEN 表示區間跨過 50 倍。

**量測條件**

- 只有雲端虛擬機，x86_64、4 vCPU。**ARM、實機與實體網路：未執行。**
- C++ 節點，`Twist`，100 Hz，5 輪交替，每輪每版 10,000 筆（不規則間隔為 3,000 筆），遺失 0。
- 「跨主機」是同一台機器的兩個 network namespace，不含實體網路延遲。簽章管線經 wireguard-go 隧道，低延遲通道經 IPsec。
- 同主機與跨主機的數字來自不同機器，不可互相比較。
- 不含操作端計時器執行緒的喚醒。從命令的預定時間起算時，倍率會低很多。
- 量測版本是 `5c3482b`。之後修改過 Python 擴充（Ctrl-C 與逾時），**沒有重新量測**；C++ 每筆命令執行的程式碼沒有變。

所有情境、原始數據與非作者重算：[量測報告](review/fast-secure/REPORT.md)。

### 簽章管線的歷史數據（100 筆）

> **歷史數據。** 延遲定義、負載與機器都不同，不可與上表比較。

benchmark 比較 plain ROS 2 command path 與 application-layer signed command
pipeline。延遲以端到端命令傳遞時間計算。

| Mode | Samples | p50 e2e | p95 e2e | p99 e2e | Max | Success Rate |
|------|--------:|--------:|--------:|--------:|----:|-------------:|
| plain | 100 | 0.745 ms | 1.119 ms | 1.231 ms | 1.262 ms | 100% |
| app_sig | 99 | 3.269 ms | 7.456 ms | 116.083 ms | 162.747 ms | 99% |

> 這組歷史數據有三個限制：app_sig 送出 100 筆只收到 99 筆，成功率應為 99%；app_sig 的延遲從簽章後才起算，不含簽章與之前的時間，
> 與 plain 不是同一個定義；當時沒有等待節點連線完成。目前的程式已修正，尚未用修正後的程式重新產生這組數據。

`app_sig` 路徑加入預期中的簽章與驗章 overhead，同時主要延遲分布仍維持在低範圍。
大多數 `app_sig` 樣本會在個位數毫秒內完成，但少數 outliers 造成 long-tail latency
distribution。因此 p99 受到 tail latency 影響，不應解讀成「永遠低於 10 ms」。

#### 延遲分布（主要範圍）

![latency](docs/fig_latency_box_zoom.png)

#### 端到端延遲 CDF

![cdf](docs/fig_latency_cdf.png)

<details>
<summary>完整延遲範圍（包含 outliers）</summary>

![full](docs/fig_latency_box_full.png)

</details>

## 重現 Benchmark

以下重跑簽章管線的 benchmark。低延遲通道見[報告第 9 節](review/fast-secure/REPORT.md#9-重現)。

完整 benchmark 執行：

```bash
source /opt/ros/humble/setup.bash
source install/setup.bash

python3 scripts/run_and_plot_benchmark.py \
  --count 100 \
  --rate-hz 20 \
  --keys-dir ./src/keys \
  --output-dir docs
```

plot-only mode 會使用既有 CSV 檔重新產生圖表，不重新執行 ROS 2 benchmark launch files：

```bash
python3 scripts/run_and_plot_benchmark.py \
  --plot-only \
  --plain-csv docs/benchmark_plain.csv \
  --app-sig-csv docs/benchmark_app_sig.csv \
  --output-dir docs
```

## 歷史 Benchmark 的環境

- ROS 2 Humble
- 本機單機 benchmark
- Count: 100
- Publish rate: 20 Hz
- Metric: 端到端命令傳遞延遲
- Mode comparison: plain vs app_sig

## 已知限制

低延遲通道：

- 只保護設定在 `channels` 的 topic，其他 topic、service 與 action 不受保護。
- 金鑰、topic 與 IPsec 都要手動設定，安裝套件後不會自動啟用。
- 載入工作區會把 `ROS_LOCALHOST_ONLY` 設為 1，其他主機的 RViz 等工具看不到 topic。要讓一般 topic 上網路，請在載入前設定
  `ROS2_PQC_LOCAL_TOPICS=0`，或在載入後設定 `ROS_LOCALHOST_ONLY=0`。載入前設定 `ROS_LOCALHOST_ONLY=0` 沒有作用，因為 ROS 的設定檔也會設成同一個值。
  2026-12-25 以前的版本雖然文件這樣寫，實際上沒有生效。
- 與操作端同一 IP、且能收到回覆的攻擊者可以阻擋新連線；已建立的連線不受影響。
- 接收端被強制終止或斷電時，最後數秒的簽章證據會遺失。
- 沒有外部密碼學審查。未執行：ARM、實機、實體網路、systemd 開機啟動、閘道模式的延遲。

簽章管線：

- 聚焦於應用層控制命令的完整性與來源驗證。
- 沒有內容加密、動態金鑰交換與自動金鑰輪替。
- 應用層只保護 signer 到 verifier 之間。`/cmd_vel/raw`、`/cmd_vel/verified` 與灌送攻擊需要 [SROS2](docs/sros2_zh.md)。
- signer 與 verifier 的時鐘必須同步在 100 ms 內，commander 與 signer 必須同步在 `ttl_ms` 內。[時鐘異常時的復原方式](docs/threat_model_zh.md)。
- 多台機器人共用一個 DDS domain 時，每台都要設定自己的 `robot_id`，否則命令會重複執行。[一對多設定](docs/threat_model_zh.md#一對多與群組)。
- 沒有設定 `ROS2_PQC_TIMING_DIR` 時，`sign_ns` 紀錄為 0。
- 上面的歷史 benchmark 來自本機單機測試。

## 後續工作

- 為簽章管線加入金鑰輪替流程（低延遲通道已有）。
- 讓低延遲通道可以一次把命令送給整個機器人群組。
- 在不占滿 CPU 核心的前提下，降低不規則命令的延遲。
- 整合 Nav2 或 TurtleBot3 command pipeline。

## 文件連結

- [Tutorial](docs/tutorial_en.md) / [繁體中文教學](docs/tutorial_zh.md)
- [架構說明](docs/architecture_zh.md) / [Architecture](docs/architecture_en.md)
- [威脅模型](docs/threat_model_zh.md) / [Threat model](docs/threat_model_en.md)
- [低延遲後量子安全通道](docs/fast_channel_zh.md)：[架構](docs/architecture_fast_zh.md)、[量測報告](review/fast-secure/REPORT.md)
- [SROS2 延遲比較](review/phase3-latency/SROS2-REPORT.md)
- [SROS2 設定](docs/sros2_zh.md) / [SROS2 setup](docs/sros2_en.md)
- [訊息格式](docs/message_spec_zh.md) / [Message spec](docs/message_spec_en.md)
- [Benchmark 說明](docs/benchmark_plan_zh.md) / [Benchmark plan](docs/benchmark_plan_en.md)
- [安全審查與修復總覽](review/README.md)
