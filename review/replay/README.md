# 重放與 sequence 審查：重現

對**真實** `signer_node` / `verifier_node` 與產品 `ReplayWindow` 做對抗式測試。不改任何產品程式碼，只新增本目錄。

## 前置

先建立審查映像（見 `review/env/README.md`）：

```bash
review/env/setup.sh          # 建立 ros2-pqc-review:humble，約 40 秒
```

## 一次跑完

```bash
review/replay/run.sh         # 自建專屬 docker network，容器內建置並依序/平行跑 T1–T6，約 80 秒
```

主機須能用 Docker。`/src` 以唯讀掛入；建置產物與測試金鑰只存在容器內，容器結束即消失（不寫回 repo）。

## 內容

| 腳本 | 對象 | 測什麼 |
|---|---|---|
| `t1_window_unit.py` | 產品 `ReplayWindow` | 邊界/極值、與獨立參考模型的 32 萬次隨機比對、記憶體有界、滿載視窗每筆耗時 |
| `t2_verifier_live.py` | 真實 verifier_node | 驗章順序、序號/身分/topic 綁定、竄改與重放、視窗內亂序交付、跳號、TTL 後重放 |
| `t3_signer_overflow.py` | 真實 SignerNode | 序號逼近 2^64 的行為（只改起始 `_sequence`） |
| `t4_scope.py` | 真實 signer + 兩個 verifier | 跨 verifier 重放、直接發佈 `/cmd_vel/verified` 繞過 |
| `t5_reorder_attack.py` + `attacker.py` | 真實 signer/verifier + 不持私鑰的攻擊者 | 端到端順序反轉與灌送排擠 |
| `t6_bench_shift.py` | 真實 bench launch | bench 序號與 signer 序號是否對齊（延遲串交界） |
| `common.py` | — | 共用：用產品 adapter/後端組訊息、啟動節點、Report |
| `in_container.sh` / `run.sh` | — | 容器內編排 / 主機入口 |

每個測試腳本可單獨在容器內執行，例如：

```bash
# 容器內，已 colcon build 並 source 後
export PYTHONPATH=/src/review/replay:$PYTHONPATH
python3 /src/review/replay/setup_keys.py
ROS_DOMAIN_ID=52 python3 /src/review/replay/t2_verifier_live.py
```

輸出以 `AS-EXPECTED` / `UNEXPECTED` 標示每項斷言。`t2` 會有 1 筆 `UNEXPECTED`，那是測試腳本本身的時序假設（前一筆 OK 命令非同步到達 `/cmd_vel/verified`），非產品缺陷，詳見 `REPORT.md` F-2 附註。

發現與判讀見 [`REPORT.md`](REPORT.md)。
