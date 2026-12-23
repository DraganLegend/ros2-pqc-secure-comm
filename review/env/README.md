# 審查環境：ROS 2 Humble + liboqs 0.14.0

驗證日期 2026-12-23，基準 commit `b15ff2d`。只新增 `review/`，未改產品程式碼。

## 重現

需要 root、Docker CLI，以及可連到 registry-1.docker.io、github.com、pypi.org、archive.ubuntu.com。

```bash
review/env/setup.sh        # 啟動 dockerd（若未執行）並建立 ros2-pqc-review:humble，約 30 至 45 秒
review/env/run_checks.sh   # 建置、測試、節點互通、benchmark 啟動，約 35 至 45 秒
BENCH_MODES='' review/env/run_checks.sh   # 略過 benchmark
```

互動使用。`/src` 唯讀，建置與金鑰都留在容器內：

```bash
docker network create pqc-<主題>
docker run -it --rm --network pqc-<主題> -v "$PWD:/src:ro" ros2-pqc-review:humble bash
# 容器內
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws
source /opt/ros/humble/setup.bash && colcon build --symlink-install && source install/setup.bash
ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite
```

同時跑多個容器時，每個都要有自己的 docker network 或 `ROS_DOMAIN_ID`。共用時，不同金鑰的
signer 會互相干擾，verifier 會回報 `result_code: 4`（SIG_INVALID）。這是測試環境造成的，不是產品發現。

## 結果

完整輸出：[results-2026-12-23.txt](results-2026-12-23.txt)

| 項目 | 狀態 | 依據 |
|---|---|---|
| Docker 可用 | PROVEN | 29.10.1，daemon 預設未啟動，手動 `dockerd` 後可用 |
| repo Dockerfile 可建置（amd64） | PROVEN，附兩項轉換 | 見下節 |
| liboqs 0.14.0 | PROVEN | commit `94b421e`，`oqs.oqs_version()` 為 0.14.0 |
| ML-DSA-44 簽章與驗章 | PROVEN | 正例通過；竄改訊息、竄改簽章、錯誤公鑰皆拒絕 |
| colcon 建置 | PROVEN | 7 個套件完成 |
| 既有測試 | PROVEN | 4 tests, 0 failures；全部在 `ros2_pqc_crypto`，其餘 Python 套件沒有測試 |
| 節點啟動與 topic 互通 | PROVEN | plain 與 app_sig 兩條路徑都收到訊息，`verify_event` 為 `ok: true` |
| repo Dockerfile 一字不改直接建置 | 未執行 | 需 proxy CA，且原檔含遞迴刪除 |
| linux/arm64（tutorial 的目標平台） | 未執行 | 本機為 x86_64 |
| 跨主機或實機通訊 | 未執行 | 全部節點都在同一容器 |

主機：Ubuntu 24.04.5、x86_64、4 vCPU Intel Xeon 2.10GHz（KVM）、15 GiB RAM、核心 6.18.44。
主機的 Ubuntu 24.04 不是 Humble 的目標版本，所以 ROS 2 只在 jammy 容器內使用。

## 與 repo Dockerfile 的差異

`setup.sh` 執行時才轉換，原檔不變：

1. 略去 `rm -rf /var/lib/apt/lists/*`，因專案規則禁止遞迴刪除。
2. liboqs-python 固定在 `7a788e3`（驗證當日的 HEAD）。原檔未固定版本，日後重建可能得到不同結果。
3. base image 固定 digest，並加入雲端環境的 proxy CA。

已知限制：

- `packages.ros.org` 在此環境無法解析，`apt-get update` 會出現警告。映像已內含 colcon，所以不影響建置；
  但不能用 apt 加裝其他 `ros-humble-*` 套件。
- liboqs-python 0.17.1-dev 搭配 liboqs 0.14.0 會印出版本不一致的 `UserWarning`。上述檢查仍通過，
  其他 API 是否相容 NOT PROVEN。

## 交給後續審查的觀察（尚未分析原因）

- app_sig benchmark（count=100）完整跑過三次，兩次只記錄 99 筆且沒有自行結束，一次 100 筆並正常結束。
  其中一次確認缺的是 sequence 99。repo 的 `docs/benchmark_app_sig.csv` 也只有 99 筆。
- app_sig 的 `e2e_ns` 直接取自 `age_ns`（`latency_runner.py` 的 `_on_verify_event`），而 plain 的
  `e2e_ns` 是 `perf_counter_ns` 差值，兩者的量測起點不同。
- 本環境有紀錄最大值的兩次 app_sig，e2e 最大為 2.376 與 3.021 ms，未出現 README 所列 116 ms 的 p99；
  另一次只記錄到 p95 為 1.619 ms。
  原 CSV 的前三筆是 162.7、115.1、64.8 ms，集中在啟動時。長尾是否能在此重現：NOT PROVEN。
