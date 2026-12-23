# 重放與 sequence：交叉反駁的重現

對「重放與 sequence」報告（commit `f6f7c49`，`review/replay/`）的獨立反駁測試。不改產品程式碼，只新增本目錄。腳本自帶 `reb_common.py`，不依賴對方目錄。

## 前置

先建立審查映像（見 `review/env/README.md`）：

```bash
review/env/setup.sh
```

## 一次跑完

```bash
review/replay-rebuttal/run.sh      # 自建專屬 docker network，容器內建置並平行跑，約 90 秒
```

`/src` 唯讀掛入；建置與測試金鑰只在容器內。

## 對應關係

| 腳本 | 反駁對象 | 做法重點 |
|---|---|---|
| `m_f1.py` | F-1 | 三個 verifier（A/B 同參數、C 用不同 `topic_name`），驗證跨行程重放與其推翻條件 |
| `m_f2.py` + `m_replay.py` + `m_shim.py` | F-2 端到端 | 威脅模型內「只重放」攻擊者 vs 可重排 MITM，各 20 輪看最後交付的指令 |
| `m_f3.py` + `m_flood.py` | F-3 機制 | 便宜灌送（錯 digest，不觸發驗章）vs 昂貴灌送（強迫驗章）對照 |
| `m_p3.py` | P-3 | 以不同方法複查「無效高序號不推高視窗」 |

每項裁決與判讀見 [`REPORT.md`](REPORT.md)。
