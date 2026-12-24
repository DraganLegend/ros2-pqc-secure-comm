# 延遲長尾與量測方法審查（第 1 階段）

- 日期：2026-12-23。產品程式碼基準：`b15ff2d`，本審查未修改產品程式碼。
- 環境：x86_64 雲端容器，4 vCPU，ROS 2 Humble、rmw_fastrtps_cpp 6.2.11、Fast DDS 2.6.12、liboqs 0.14.0。三個節點都在同一個容器。
- **絕對毫秒數不可推論到實機或 arm64。** 可沿用的是機制與量測方法上的問題。
- 狀態用語：PROVEN 指在本環境有直接證據；NOT PROVEN 指證據不足；未執行指沒有做。

## 結論

1. **長尾可以重現，而且是啟動效應。** 未修改的產品 benchmark 跑 20 次，5 次出現與既有 CSV 同型的長尾，最大 108.0 ms。
2. **本環境的原因是 DDS 啟動配對的時間差（PROVEN）。** 發佈端已配對、接收端尚未配對時送出的第一筆會被漏接，要等 Fast DDS 的 `initialAcknackDelay`（預設 70 ms）到期才重傳。reliable 通道按順序交付，後面幾筆準時到達也得一起等。
3. **簽章與驗章不是原因（本環境 PROVEN）。** 把密碼運算換成固定值，長尾仍在；等配對完成再發佈，30 次執行都沒有長尾，也沒有遺失。
4. **歷史 CSV 那次 162.7 ms 的原因仍是 NOT PROVEN。** 它的形狀與上述機制相符，但 verifier 單次阻塞也能產生同樣形狀，CSV 沒有足夠欄位區分。
5. **README 的 app_sig 數字不是端到端延遲。** 暖機後 `age_ns` 只涵蓋真實端到端的約 48%，而且看不到發生在 signer 之前的長尾。

| 編號 | 發現 | 嚴重度 | 狀態 |
|---|---|---|---|
| LAT-01 | 啟動長尾來自 DDS 配對時間差與重傳計時器 | 中 | 本環境 PROVEN；歷史那次 NOT PROVEN |
| LAT-02 | app_sig 的 `e2e_ns` 其實是 `age_ns`，與 plain 不對等 | 中 | PROVEN |
| LAT-03 | 遺失任一筆，latency_runner 就不會結束 | 中 | PROVEN |
| LAT-04 | 以 signer 的 sequence 配對 runner 的編號，啟動遺失後整批錯位 | 中 | PROVEN |
| LAT-05 | 成功率與百分位數不計遺失；p99 由單一啟動事件決定 | 中 | PROVEN |
| LAT-06 | 命令在 signer 之前的延遲不受 TTL 約束，舊命令會得到新時間戳 | 中 | 延遲不可見 PROVEN；安全影響交 TTL 討論串 |
| LAT-07 | CPU 競爭造成另一種持續性的尾端 | 低 | PROVEN |
| LAT-08 | 首次簽章較慢，但不足以造成長尾 | 資訊 | PROVEN |
| LAT-09 | `sign_ns` 固定為 0，`verify_ns` 不等於驗章時間 | 低 | PROVEN |

嚴重度依對量測可信度與啟動階段控制命令的影響評定，是審查者的判斷。

## 重現方式

```bash
review/env/setup.sh
docker network create pqc-latency
docker run -d --name lat --network pqc-latency -v "$PWD:/src:ro" ros2-pqc-review:humble sleep infinity
docker exec lat bash /src/review/latency/run_all.sh        # 全部實驗，約 40 至 45 分鐘，刻意不平行
docker exec -w /src/review/latency -e PYTHONDONTWRITEBYTECODE=1 lat python3 analyze.py /tmp/lat/cold
```

以下命令若以 `$ ` 開頭，都在該容器的 `/src/review/latency` 執行，並已 `source prepare.sh`。
不重跑也能檢查：原始資料在 `data/`，解開 `probe_json.tgz` 後可直接餵給 `analyze.py` 與 `first_msgs.py`。

`probe.py` 以子類別包住未修改的 `SignerNode` 與 `VerifierNode`，記錄每筆訊息的 DDS 接收時間、callback、簽章、驗章與發佈時間。
真實端到端 `e2e` 定義為 runner 呼叫 publish 到 runner 收到 `/cmd_vel/verified`，用 `linear.x` 內的編號配對，跨行程使用同一個 CLOCK_MONOTONIC。

## 對照實驗結果

20 Hz。cold、matched、ann、ack 每次 40 筆，warm 每次 100 筆，共 420 次執行。單位 ms；遺失欄為 raw / signed / event 三段。

| 條件 | 執行數 | 送出 | 收到 | p50 | p95 | p99 | 最大 | 遺失 | 有 >10 ms 的執行 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| cold（與產品相同，啟動即發佈） | 30 | 1200 | 1196 | 2.586 | 3.477 | 11.455 | 126.463 | 2/0/2 | 5/30 |
| cold_nocrypto（簽驗章換成固定值） | 30 | 1200 | 1190 | 2.307 | 3.078 | 73.156 | 128.234 | 2/6/2 | 8/30 |
| cold_precrypto（先做 50 次簽驗章） | 30 | 1200 | 1191 | 2.582 | 3.593 | 116.093 | 215.947 | 3/5/1 | 13/30 |
| **matched（等配對完成才發佈）** | 30 | 1200 | 1200 | 2.648 | 3.404 | 4.210 | 6.573 | 0/0/0 | **0/30** |
| cold_1cpu（全部綁在 1 顆 CPU） | 30 | 1200 | 1159 | 2.851 | 5.236 | 117.489 | 192.484 | 38/1/2 | 20/30 |
| cold_burn8（8 個 CPU burner） | 30 | 1200 | 1124 | 7.567 | 15.721 | 76.227 | 135.846 | 54/21/0 | 30/30 |
| warm（matched 後再暖機 20 筆） | 10 | 1000 | 1000 | 2.359 | 2.955 | 3.297 | 5.373 | 0/0/0 | 0/10 |
| warm_nocrypto | 10 | 1000 | 1000 | 2.095 | 2.576 | 2.860 | 3.121 | 0/0/0 | 0/10 |
| warm_1cpu | 10 | 1000 | 1000 | 2.565 | 3.204 | 3.579 | 6.637 | 0/0/0 | 0/10 |
| warm_burn8 | 10 | 1000 | 1000 | 7.141 | 13.193 | 17.196 | 22.420 | 0/0/0 | 10/10 |
| ack10（`initialAcknackDelay` 10 ms） | 30 | 1200 | 1193 | 2.623 | 3.345 | 13.412 | 65.495 | 1/1/5 | 8/30 |
| ack70（明寫預設值 70 ms） | 30 | 1200 | 1196 | 2.632 | 3.288 | 28.751 | 125.556 | 0/2/2 | 6/30 |
| ack200（200 ms） | 30 | 1200 | 1190 | 2.619 | 3.599 | 202.045 | 258.267 | 3/2/5 | 9/30 |
| ann20（discovery 公告週期 20 ms） | 30 | 1200 | 1197 | 2.569 | 3.478 | 80.831 | 128.377 | 1/1/1 | 12/30 |
| ann100（明寫預設值 100 ms） | 30 | 1200 | 1187 | 2.586 | 3.408 | 114.504 | 132.350 | 2/6/5 | 14/30 |
| ann300（300 ms） | 30 | 1200 | 1158 | 2.552 | 3.317 | 71.800 | 126.287 | 6/32/4 | 8/30 |
| inject_cb165（verifier 首個 callback 睡 165 ms） | 10 | 400 | 396 | 2.512 | 148.675 | 280.599 | 290.312 | 0/4/0 | 10/10 |
| inject_spin1500（verifier 在 spin 前睡 1.5 s） | 10 | 400 | 198 | 8.446 | 452.362 | 501.217 | 501.266 | 0/202/0 | 10/10 |

未修改的產品 benchmark，各 20 次、每次 100 筆，數值為產品自己記錄的 `e2e_ns`：

| 模式 | 記錄 | p50 | p95 | p99 | 最大 | 沒有自行結束 |
|---|--:|--:|--:|--:|--:|--:|
| plain | 2000/2000 | 0.355 | 0.453 | 0.537 | 2.404 | 0/20 |
| app_sig | 1997/2000 | 1.068 | 1.332 | 2.122 | 108.028 | 2/20 |

彙總 p99 對長尾的頻率很敏感：長尾集中在少數執行的前幾筆，同一設定重跑，p99 就從 11.5 到 114.5 ms 不等（cold、ack70、ann100）。
比較條件時請看「有 >10 ms 的執行」與每次執行的最大值，不要比 p99。

---

## LAT-01 啟動長尾來自 DDS 配對時間差與重傳計時器

**位置**
- `src/ros2_pqc_bench/ros2_pqc_bench/latency_runner.py:63`、`:68-80`：建立 timer 後直接發佈，沒有等待 subscriber 配對。
- `src/ros2_pqc_bringup/launch/bench_app_sig.launch.py:37-65`：三個行程同時啟動。
- `src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py:60-71`、`src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py:62-78`：RELIABLE、KEEP_LAST。
- `docs/benchmark_app_sig.csv:2-5`：歷史長尾四筆。

**前提**：節點啟動後不等配對就發佈。demo 與 benchmark 都是如此。

**影響**：最前面幾筆命令延遲約 100 ms 以上，或直接遺失。延遲的命令仍在 500 ms TTL 內，會被驗證通過並發佈。

**既有資料**

```text
$ python3 history.py /src/docs/benchmark_app_sig.csv
n=99 缺 sequence=[0] e2e_ns 全等於 age_ns=True
全部 p50/p95/p99/max     3.269 7.456 116.083 162.747
去除 sequence 1-4        3.252 6.499 7.451 7.568
推算 verifier 開始處理時間 = 週期*(seq-1) + age（ms，以 seq 1 簽章時間為 0）
  seq1=162.7，seq2=165.1，seq3=164.8，seq4=166.6，seq5=203.2，seq6=252.0，seq7=304.1
```

假設簽章間隔為 50 ms，四筆在 verifier 開始處理的時間落在 162.7 至 166.6 ms，全距 3.9 ms。
所以四筆是**一次**停頓後集中放行，不是四個獨立的離群值。

**重現：未修改的產品**

```text
$ bash run_product_bench.sh /tmp/lat/product 20
$ python3 product_summary.py /tmp/lat/product
plain: runs=20 n=2000/2000 p50=0.355 p95=0.453 p99=0.537 max=2.404 非0 result=0
app_sig: runs=20 n=1997/2000 p50=1.068 p95=1.332 p99=2.122 max=108.028 非0 result=0
  app_sig.01.csv: 缺 []；>10 ms [(0, 97.0), (1, 96.2), (2, 96.2), (3, 57.0)]
  app_sig.05.csv: 缺 []；>10 ms [(0, 108.0), (1, 58.8)]
  app_sig.06.csv: 缺 []；>10 ms [(0, 98.5), (1, 97.6), (2, 97.5), (3, 59.7), (4, 10.1)]
  app_sig.09.csv: 缺 []；>10 ms [(0, 107.4), (1, 58.3)]
  app_sig.10.csv: 缺 [0, 1]；>10 ms [(2, 107.5), (3, 58.5)]
  app_sig.20.csv: 缺 [0]；>10 ms []
```

第 10 次執行缺開頭兩筆，接著是遞減的長尾，與歷史 CSV「缺 sequence 0，接著遞減」同型。

**重現：逐段時間軸**

```text
$ python3 first_msgs.py /tmp/lat/cold cold
cold.05.runner.json: node 就緒 signer= -10.8 verifier=  -8.3 runner= -50.4
  0 raw    0.0→   0.1→   0.4 | signed    1.7→ 115.4→ 115.8 | matched 1/1 | age 115.5
  1 raw   50.0→  50.1→  50.4 | signed   50.8→  51.0→ 116.9 | matched 1/1 | age 66.5
  2 raw  100.0→ 100.2→ 100.5 | signed  101.1→ 101.3→ 117.5 | matched 1/1 | age 16.9
  3 raw  150.1→ 150.3→ 150.6 | signed  151.1→ 151.3→ 151.6 | matched 1/1 | age 1.0
```

箭頭依序是 publish、DDS 接收、callback 開始。第 0 筆 publish 時 signer 端已配對，卻在 114 ms 後才到。
第 1、2 筆 0.2 ms 就到了，但要等第 0 筆補齊才交付。

**因果檢驗**

| 介入 | 預測 | 結果 |
|---|---|---|
| 等配對完成才發佈 | 長尾消失 | 0/30。預設設定三組（cold、ann100、ack70）合計 25/90，Fisher p=0.0004 |
| 拿掉密碼運算 | 若為密碼運算造成，應消失 | 仍有 8/30，未消失 |
| 公告週期 20 / 100 / 300 ms | 若由公告週期決定，最大值應隨之改變 | 都約 107 至 132 ms，**此假設被推翻** |
| `initialAcknackDelay` 10 / 70 / 200 ms | 最大值應隨之平移 | 長尾執行多為 59–66 / 117–126 / 249–258 ms，**相符** |

最後一列例外：ack10 有一次 25.2 ms，ack200 有一次 215.5 ms。單看 cold 對 matched 是 5/30 對 0/30，p=0.052，所以主要依據是合併比較與 `initialAcknackDelay` 的平移。

Fast DDS 2.6.12 原始碼與此一致：`ReaderAttributes.h:45` 預設 70 ms；`StatefulReader.cpp` 的 `acceptMsgFrom` 會拒收未配對 writer 的資料；
`WriterProxy.cpp:520-554` 在延遲到期後送出首個 ACKNACK；`StatefulWriter.cpp:1931-1946` 收到後送 heartbeat，之後才進入 NACK 重傳。

**尚未證明**
- 接收端的配對時刻是由原始碼與介入結果推得，沒有直接記錄。
- 歷史 162.7 ms 的原因：NOT PROVEN。本環境預設設定下，單段長尾約 100 至 130 ms，沒有出現 162.7 ms 的 `age_ns`。
  `inject_spin1500` 顯示 verifier 在 spin 前停頓也會產生同樣的集中放行。sequence 0 沒有記錄，因此也不能排除它的 callback 曾經阻塞。

**推翻條件**：配對完成後再發佈仍出現同型長尾；或改變 `initialAcknackDelay` 而長尾不平移；或歷史執行的 DDS 記錄顯示第一筆準時到達。

## LAT-02 app_sig 的 e2e_ns 其實是 age_ns，與 plain 不對等

**位置**
- `latency_runner.py:112`：`e2e_ns=int(msg.age_ns)`；`:89`：plain 用 `perf_counter_ns` 差值。
- `signer_node.py:83`：起點是 signer callback 內；`verifier_node.py:87-90`：終點是 verifier callback 剛開始。
- `README.md` Benchmark Results：稱其為 "end-to-end command delivery time"。

**前提**：使用現有 benchmark 或引用 README 的比較表。

**影響**：不含 runner 到 signer 的傳輸與排隊、驗章、verified 命令的發佈與接收。app_sig 被低估，而 plain 是同一節點收發的完整來回，兩者不能相減當作簽章成本。

```text
$ python3 extra_stats.py data/messages.csv.gz      # 節錄 E2、E3
  cold: e2e 5，age 1，只在 e2e 出現 4
  ann100: e2e 14，age 4，只在 e2e 出現 10
  e2e p50=2.359 age p50=1.121 差值 p50=1.223 ms；比例 p50=0.483
```

也就是說，產品看到的長尾執行數少於實際。`docs/benchmark_plan_zh.md` 對 `age_ns` 的定義是正確的，問題在 `e2e_ns` 的填值與 README 的說法。

**推翻條件**：找到任何路徑讓 app_sig 的 `e2e_ns` 使用 runner 的送出時間，或逐筆配對顯示 `age_ns` 與真實端到端相等。

## LAT-03 遺失任一筆，latency_runner 就不會結束

**位置**：`latency_runner.py:138-140` 只在收滿 `count` 筆時設定 `done`；`:149-150` 的迴圈沒有逾時；`:68-71` 送完後只取消 timer。
`scripts/run_and_plot_benchmark.py:45` 的 `subprocess.run` 也沒有 timeout。

**前提**：raw、signed、event 任一段遺失一筆。啟動即發佈時很容易發生。

**影響**：benchmark 永久卡住，自動化流程需人工中斷。這解釋了環境討論串看到的 99/100。

```text
$ bash repro_hang.sh          # 確定性重現：runner 先跑 1.5 s，再啟動 signer 與 verifier
latency_runner exit=124（124 = 14 s 逾時；100 筆 / 20 Hz 應約 5 s 結束）
CSV 筆數=70/100
首兩列：
81a839b1cc6b,app_sig,0,0,435199,4815380,4815380,0
81a839b1cc6b,app_sig,1,0,388008,1113245,1113245,0
末列：
81a839b1cc6b,app_sig,69,0,383103,1340586,1340586,0
收到的一則 SignedTwist：sequence 與 runner 寫入 linear.x 的編號
  linear:
    x: 30.0
sequence: 0
```

自然發生率：產品 benchmark 20 次中 2 次（第 10 次 98 筆、第 20 次 99 筆，exit=124）。
探針顯示有遺失的執行數：cold 4/30，ann100 8/30，ack70 3/30，cold_1cpu 30/30，cold_burn8 30/30；matched 0/30，warm 0/10。

**推翻條件**：在有遺失的情況下 `latency_runner` 仍自行結束。

## LAT-04 以 signer 的 sequence 配對 runner 的編號，啟動遺失後整批錯位

**位置**：`latency_runner.py:73`、`:78` 以 runner 自己的編號存送出時間；`:100-101` 用 `msg.sequence` 取出，但那是 signer 自己的計數（`signer_node.py:46`、`:103`、`:113`）。

**前提**：signer 漏收開頭任何一筆，或 signer 中途重啟。

**影響**：CSV 的 `sequence` 不是 runner 送出的那一筆，缺號會出現在尾端而非真正遺失的位置。
目前 `sent_ns` 取出後沒有使用，所以延遲值未受影響；但若只把 LAT-02 改成用 `sent_ns` 計算，每錯一筆就會多出一個發佈週期（20 Hz 為 50 ms）的假延遲。

證據見 LAT-03 的輸出：`linear.x` 為 30 的命令，sequence 是 0；CSV 記錄 0 至 69，真正遺失的是開頭 30 筆。
對照實驗中 cold 有 2/30 次執行錯位，cold_1cpu 30/30，cold_burn8 24/30（`extra_stats.py` E6）。

**推翻條件**：signer 漏收開頭訊息後，CSV 的 `sequence` 仍等於 `linear.x`。

## LAT-05 成功率與百分位數不計遺失；p99 由單一啟動事件決定

**位置**：`scripts/run_and_plot_benchmark.py:263-272`，分母是 CSV 列數而非送出數；`:92` 另外濾掉 `e2e_ns` 為 0 的驗證失敗。`docs/benchmark_summary.md` 與 README 寫 100.0% (99/99)。

**前提**：有任何遺失或驗證失敗。

**影響**：遺失一筆仍顯示 100%。歷史執行設定為 100 筆、記錄 99 筆，以送出數計為 99%。
另外 n=99 時 p99 幾乎等於第二大值，README 的 116.083 ms 完全來自 LAT-01 那一次停頓；去掉前四筆後 p99 為 7.451 ms。這不表示應該刪掉它們，而是啟動與穩態應分開報告。

重現：`$ python3 history.py /src/docs/benchmark_app_sig.csv`，輸出見 LAT-01。

**推翻條件**：歷史執行的 `count` 其實是 99。repo 沒有保存當次命令，README 與 `benchmark_summary.md` 的重現說明寫的是 100。

## LAT-06 命令在 signer 之前的延遲不受 TTL 約束

**位置**：`signer_node.py:83-84`、`:102`：`source_stamp` 是 signer 處理時的時間；`verifier_node.py:88-90`、`:138`：TTL 以它計算。

**前提**：命令在 `/cmd_vel/raw` 或 signer 佇列中延遲。

**影響**：舊命令會得到全新的時間戳並通過驗證。安全嚴重度由 TTL 與時鐘討論串裁決，這裡只提供量測證據。

```text
$ python3 first_msgs.py /tmp/lat/cold cold
cold.22.runner.json: node 就緒 signer=  -7.6 verifier=  -5.8 runner= -50.4
  0 raw    0.0→ 114.5→ 114.8 | signed  116.3→ 116.5→ 117.0 | matched 1/1 | age 2.2
```

命令實際已過 117 ms，`age_ns` 只有 2.2 ms。ack200 條件中 raw 段延遲最高 254.9 ms，該條件所有訊息的 `age_ns` 最大只有 4.6 ms，沒有任何一筆被拒。
raw 段延遲超過 500 ms 的情況：未執行。

**推翻條件**：找到 signer 或 verifier 檢查原始命令時間的程式碼。`geometry_msgs/Twist` 本身沒有時間戳。

## LAT-07 CPU 競爭造成另一種持續性的尾端

**位置**：三個節點都用單執行緒 `rclpy.spin`（`signer_node.py:122`、`verifier_node.py:171`、`latency_runner.py:150`）。

**前提**：主機 CPU 過載。實驗用 4 vCPU 加 8 個 burner。

**影響**：暖機後 p50 由 2.36 升到 7.14 ms，p99 由 3.30 升到 17.20 ms。>10 ms 的有 237 筆，散布到第 99 筆，主要耗在等待 callback 與 DDS 交付。
形狀與歷史長尾不同，歷史長尾只在最前面。它會提高啟動遺失率，但不是必要條件：cold 沒有外加負載也會出現長尾。

重現：`$ python3 run_matrix.py /tmp/x 10 warm warm_burn8`，再用 `analyze.py /tmp/x`；本次輸出在 `data/stats.txt`。

**推翻條件**：同負載下暖機後的尾端與無負載相同。

## LAT-08 首次簽章較慢，但不足以造成長尾

**位置**：`signer_node.py:52-54` 與 `verifier_node.py:54-56`，liboqs 在建立 subscription 之前載入，不會計入訊息延遲。

```text
$ python3 extra_stats.py data/messages.csv.gz      # 節錄 E4，單位 ms
  cold: sign 首筆 p50=0.91 max=3.17，其後 p50=0.18 max=0.47；verify 首筆 p50=0.17 max=0.28，其後 p50=0.10 max=0.27
  cold_precrypto: sign 首筆 p50=0.15 max=0.58，其後 p50=0.18 max=0.58；verify 首筆 p50=0.09 max=0.16，其後 p50=0.10 max=0.44
```

首次簽章多約 0.7 ms，預先運算可消除，但長尾仍出現 13/30。這個比例高於 cold 的 5/30，沒有證據支持預先運算會加重長尾，也可能是啟動時間改變所致，NOT PROVEN。

**推翻條件**：在 arm64 或歷史主機量到首次簽章或驗章超過 100 ms。arm64：未執行。

## LAT-09 sign_ns 固定為 0，verify_ns 不等於驗章時間

**位置**：`latency_runner.py:109` 寫死 0，README 已揭露此限制；`verifier_node.py:87`、`:152`，`verify_ns` 涵蓋整個處理流程，包括每筆重新讀公鑰檔（`key_store.py:80`）與發佈 verified 命令（`:147`）。

**影響**：不能用現有 CSV 判斷簽章成本，也不能把 `verify_ns` 當成 ML-DSA-44 驗章時間。文件把它定義為 "verifier processing time"，定義本身沒有錯。

```text
$ python3 extra_stats.py data/messages.csv.gz      # 節錄 E5
  verify_ns p50=0.365，backend.verify p50=0.095 ms
```

**推翻條件**：在相同訊息上兩者相等。

---

## 建議（第 1 階段未實作）

1. benchmark 等四個 topic 都配對後再發佈，並把啟動與穩態分開報告。
2. 在 runner 端以命令內的編號配對，量 publish 到收到 `/cmd_vel/verified`；LAT-02 與 LAT-04 要一起改。
3. 送完後設定收尾逾時，並輸出送出數、記錄數與遺失數。
4. 增加跨行程但不簽章的對照組，才能分離簽章成本。

只縮短 `initialAcknackDelay` 會縮短停頓，但 ack10 仍有遺失與約 60 ms 的長尾，不能取代等待配對。

## 限制與未執行

- arm64、實機、跨主機網路、其他 RMW：未執行。
- 歷史 benchmark 的主機、負載與 DDS 記錄不在 repo 內。
- 探針會增加少量成本，並多一個 `/cmd_vel/verified` 訂閱者。未修改的產品 benchmark 也重現了長尾，所以長尾不是探針造成的。
- 每種 warm 與 inject 條件只有 10 次執行。0/30 不代表機率為零，95% 信賴上限約 10%。
- liboqs-python 0.17.1-dev 與 liboqs 0.14.0 的版本警告仍在，本次未見由它造成的錯誤。
- 試跑（每條件 1 次）未併入統計。

## 檔案

| 檔案 | 內容 |
|---|---|
| `probe.py`、`run_matrix.py`、`run_all.sh` | 探針與實驗排程 |
| `run_product_bench.sh`、`repro_hang.sh` | 未修改產品的重複執行與卡住重現 |
| `analyze.py`、`first_msgs.py`、`extra_stats.py`、`product_summary.py`、`history.py` | 分析 |
| `ack*.xml`、`ann*.xml` | Fast DDS 介入設定 |
| `data/messages.csv.gz`、`data/probe_json.tgz`、`data/product_bench.tgz` | 逐訊息資料、探針原始輸出、產品 benchmark 的 CSV 與記錄 |
| `data/*.txt` | 本報告引用的完整輸出 |
