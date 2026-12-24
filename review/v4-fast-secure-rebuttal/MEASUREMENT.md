# 反駁：加速版量測（REPORT.md 第 1 節）

- 對象：`claude/project-thread-oycu3v` @ `425ac16`（量測產品碼 `5c3482b`，量測時 commit `9d15cb7` 只多改量測參數檔；`src/ros2_pqc_fast` 與我審過的 5c3482b 相同，`git diff 5c3482b..425ac16 -- src/ros2_pqc_fast` 為空）。
- 原始數據：`review/fast-secure/raw/run3.tar.xz`（local／irregular／tunnels），每行「序號 延遲奈秒」，負值為遺失。
- 方法（獨立）：**不使用作者的 `analyze.py`**。自寫 `output/recompute_fast.py`，用 numpy 線性（type-7）與 nearest-rank 兩種百分位各算一次；每輪倍率 = 參考版 pX ÷ 加速版 pX；幾何平均 + t 分布 95% 區間（df=輪數−1）；遺失 = 負值行數，另檢查每檔筆數是否齊全。

## 裁決：數字無法推翻

獨立重算的**倍率、95% 區間、50 倍裁決，與 REPORT 第 1 節表格完全一致**（線性與 nearest-rank 兩法結果相同，因為 10,000／3,000 筆的百分位剛好落在整數名次）。所有條件、所有輪次 **遺失 = 0 且筆數齊全**（local/tunnels 各 10,000、irregular 3,000）。文字主張都在證據範圍內，誠實標示未達與 NOT PROVEN。

### 同機（參考版 existing_cpp，5 輪）

| 情境（加速版） | p50 倍率[95%] | p95 | p99 | 我的 50 倍裁決 | 與作者一致 |
|---|---|---|---|---|---|
| 預設 fast_shm_cpp | 71.8 [62.5, 82.6] | 57.9 [45.3, 74.0] | 40.0 [24.1, 66.5] | p50 PROVEN；p95/p99 NOT PROVEN | ✓ |
| spin_shm_cpp | 95.2 [84.9, 106.7] | 69.4 [54.5, 88.3] | 60.0 [45.2, 79.5] | p50/p95 PROVEN；p99 NOT PROVEN | ✓ |
| UDP fast_udp_cpp | 34.3 [30.4, 38.8] | 30.8 | 22.2 | 未達 | ✓ |
| UDP spin_udp_cpp | 47.3 [42.5, 52.6] | 39.6 | 35.2 | p50 NOT PROVEN；p95/p99 未達 | ✓ |
| Python fast_shm_py | 42.2 [32.6, 54.6] | 37.0 | 26.7 | p50/p95 NOT PROVEN；p99 未達 | ✓ |

不規則間隔（irregular，3,000 筆/輪）：fast_shm_cpp p50 14.0 [12.1, 16.2]（未達）；spin_shm_cpp p50 86.5 [75.5, 99.1] PROVEN、p95 68.1 PROVEN、p99 52.3 [40.4, 67.7] NOT PROVEN。皆與作者一致。

### 跨主機（參考版 wg_existing_cpp，GitHub Actions，5 輪）

| 情境 | p50 倍率[95%] | 與作者一致 |
|---|---|---|
| ipsec_existing_cpp | 1.1 [1.1, 1.1] | ✓ |
| wg_fast_cpp | 7.1 [6.4, 7.9] | ✓ |
| kwg_fast_cpp | 10.5 [8.9, 12.4] | ✓ |
| kwg_spin_cpp | 12.9 [11.4, 14.6] | ✓ |
| ipsec_fast_cpp（採用） | 18.1 [16.1, 20.4] | ✓ |
| ipsec_spin_cpp | 22.4 [20.0, 25.0] | ✓ |
| wire_spin_cpp（無第二層） | 28.9 [25.8, 32.5] | ✓ |

**所有跨主機情境 50 倍皆未達**（最快的 wire_spin 上限 32.5 仍 < 50）。

## 文字是否超出證據（逐項查核，皆成立）

1. 「連不加隧道也只有 29 倍，所以少掉第二層也換不到 50 倍」——wire_spin_cpp（無第二層、spin，是最快的跨主機加速情境）p50 28.9 [25.8, 32.5]，連上限都 < 50。**成立**。
2. 「IPsec 第二層在 spin 下增加的 p50 約 12 µs（53 對 42）」——ipsec_spin p50 中位 ≈53.0 µs、wire_spin ≈41.6 µs，差 ≈11.4 µs。**成立（約）**。
3. 「經 wireguard-go 的 p50 是經 IPsec 的約 2.5 倍（預設）」——wg_fast p50 ≈168.2 ÷ ipsec_fast ≈64.9 = 2.59。**成立**。
4. 「核心 WireGuard 的 p95、p99 約 1 ms，五輪都有，因此不採用；原因未查，NOT PROVEN」——kwg_fast/kwg_spin 的 p95/p99 倍率≈1（相對 ref ≈1.5–2 ms），長尾確實存在；原因標 NOT PROVEN。**誠實**。
5. 「遺失為 0：所有條件、所有輪次」——獨立重算證實全部 loss=0、筆數齊全。**成立**。
6. 「同機 p50 由第一版 21–26 µs 變成 32–40 µs；逐筆簽章造成多少增加 NOT PROVEN」——fast_shm_cpp 各輪 p50 落在 32–40 µs；因未與第一版交替量測，標 NOT PROVEN。**誠實**。
7. 「50 倍只有同機、固定頻率的 p50 達到；跨主機沒有達到」——與重算完全一致。**成立**。

## measure.py 是否對某一版不公平（查核：公平）

- **起訖點相同**：`bench/pqcf_bench.cpp:62` 在 `if (fast)` 分支**之前**把 `now()` 寫入 `message.linear.x`，topic 與 fast 兩模式都在「publish 之前」打時間戳；接收端 callback 以 `now() − 時間戳`（:76-78）計算，兩模式相同。量的是同一段 publish→callback。
- **順序交替**：`measure.py` 每隔一輪反轉條件順序（`number % 2`），抵銷暖機/漂移。我的自跑也看到 round1 順序反轉。
- **同一網路路徑**：跨主機各比較用相同隧道位址與同一份 `dds_tunnel.xml`（含 interfaceWhiteList，避免同機 veth 直連繞過隧道）。頭條倍率以 wg_existing 為參考雖同時含「管線 + 隧道」兩變因，但作者另給 ipsec_existing（1.1x，顯示隧道選擇對現有版幾乎無差）與 fast 經 wg vs ipsec（顯示隧道對加速版的影響），可分解，頭條即「實際部署對實際部署」的誠實數字。

## tunnel_check.sh 線路檢查（查核：相符）

GHA `tunnel-bench.yml` run **51534424535**（head `9d15cb7`，success，07:17Z）日誌與 REPORT「線路上看得到什麼」表相符：

```
wire:  497 packets, not ESP or IKE: 497, identity names in clear: 2   # 無第二層：身分名明文 2 次
ipsec: 630 packets, not ESP or IKE: 0,   identity names in clear: 0   # 經 IPsec：零明文、零身分外洩
down:  plaintext packets on the link: 0                               # charon 停+flush SA 後（含 IPv6）零明文
```

## 獨立環境自跑（不同主機，短測佐證）

在我自己的容器（與主機一、二皆不同的 CPU）建置全套件，`measure.py --rounds 2 --count 2000 --only existing_cpp fast_shm_cpp spin_shm_cpp`（交替），自寫腳本重算：

| 情境 | 我的環境 p50 倍率（幾何平均） | 作者主機一 | 遺失 |
|---|---|---|---|
| existing_cpp（參考，p50 約 2.4–3.3 ms） | 1 | 1 | 0 |
| fast_shm_cpp | 70.7x | 72x | 0 |
| spin_shm_cpp | 86.1x | 95x | 0 |

不同主機上同機 p50 倍率落在同一量級（約 70x／86x），與「50 倍只有同機、固定頻率 p50 達到」一致。絕對值與作者不可互比（不同 CPU），但方向與結論相符。

## 結論

REPORT 第 1 節的量測數字**無法推翻**：獨立重算逐格相符、遺失為 0、文字不超出證據、`measure.py` 對兩版公平、線路檢查與 GHA 相符，且不同主機的自跑也重現同機 ~70x／~86x 的 p50。兩項安全要求（執行前每筆簽章證據、跨主機兩層保密）皆有實證；50 倍僅同機固定頻率 p50 達到，跨主機未達——作者已如此聲明。本範圍無需再改程式。

## 重現檔案
- `output/recompute_fast.py`：獨立重算（numpy 線性 + nearest-rank）。用法：`mkdir data && tar xJf review/fast-secure/raw/run3.tar.xz -C data && python3 recompute_fast.py data/run3`。
- 自跑：於含 ML-KEM 的 liboqs 映像 `colcon build` 全套件後執行上述 `measure.py`。
