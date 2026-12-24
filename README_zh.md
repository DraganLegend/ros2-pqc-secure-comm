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

## 🏗 系統架構

![architecture](docs/architecture.png)

## 📊 效能測試結果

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

### 延遲分布（主要範圍）

![latency](docs/fig_latency_box_zoom.png)

### 端到端延遲 CDF

![cdf](docs/fig_latency_cdf.png)

<details>
<summary>完整延遲範圍（包含 outliers）</summary>

![full](docs/fig_latency_box_full.png)

</details>

## 重現 Benchmark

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

## Benchmark 環境

- ROS 2 Humble
- 本機單機 benchmark
- Count: 100
- Publish rate: 20 Hz
- Metric: 端到端命令傳遞延遲
- Mode comparison: plain vs app_sig

## 已知限制

- 本 MVP 聚焦於應用層控制命令的完整性與來源驗證。
- 尚未提供 payload encryption。
- 尚未實作 dynamic key exchange 與 key rotation。
- 應用層只保護 signer 到 verifier 之間。`/cmd_vel/raw`、`/cmd_vel/verified` 與灌送攻擊需要 [SROS2](docs/sros2_zh.md)。
- signer 與 verifier 的時鐘必須同步在 100 ms 內，commander 與 signer 必須同步在 `ttl_ms` 內。[時鐘異常時的復原方式](docs/threat_model_zh.md)。
- 多台機器人共用一個 DDS domain 時，每台都要設定自己的 `robot_id`，否則命令會重複執行。[一對多設定](docs/threat_model_zh.md#一對多與群組)。
- `sign_ns` 保留給未來 signer-side timing，目前紀錄為 0。
- 目前 benchmark 結果來自本機單機測試。
- 跨裝置與真實機器人網路延遲屬於後續評估方向。

## 後續工作

- 增加兩個 container 的分散式 ROS 2 benchmark 情境。
- 增加跨裝置 Wi-Fi 或 VPN benchmark。
- 補上 signer-side timing instrumentation。
- 加入 key rotation 與 trust-store update workflow。
- 評估 ML-KEM session-key establishment，作為未來 encrypted channel 的基礎。
- 比較 SROS2 / DDS-Security 與本專案應用層 PQC 方法的差異。
- 整合 Nav2 或 TurtleBot3 command pipeline。

## 文件連結

- [Tutorial](docs/tutorial_en.md) / [繁體中文教學](docs/tutorial_zh.md)
- [架構說明](docs/architecture_zh.md) / [Architecture](docs/architecture_en.md)
- [威脅模型](docs/threat_model_zh.md) / [Threat model](docs/threat_model_en.md)
- [低延遲後量子安全通道](docs/fast_channel_zh.md)
- [SROS2 設定](docs/sros2_zh.md) / [SROS2 setup](docs/sros2_en.md)
- [訊息格式](docs/message_spec_zh.md) / [Message spec](docs/message_spec_en.md)
- [Benchmark 說明](docs/benchmark_plan_zh.md) / [Benchmark plan](docs/benchmark_plan_en.md)
- [安全審查與修復總覽](review/README.md)
