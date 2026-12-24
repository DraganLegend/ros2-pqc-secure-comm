# PR 3 合併前補審：共享記憶體連接、輪詢預測、Python 介面

- 對象：`claude/project-thread-oycu3v` @ `5c3482b`（之後到 `fc702f9` 為止 `src/` 沒有變）。行號指 `src/ros2_pqc_fast/src/`。
- 環境：雲端 amd64 容器，單機。除註明外每個情境執行一次。

**結論：必須先改 1 項（M1），其餘沒有擋合併的問題。**

## M1（中，PROVEN）Python 接收程式收命令時，Ctrl-C 停不下來

`python.cpp:172-178`：輪詢期間會反覆呼叫 `decode` 預熱。Python 的訊號處理就在這時執行，丟出 `KeyboardInterrupt`，第 175 行的 `PyErr_Clear()` 卻把所有例外清掉。

以 `docs/fast_channel_zh.md` 的 Python 範例寫成接收程式，每 0.25 秒送一次 SIGINT，各 3 次：

| 命令頻率 | 有沒有 `rclpy.init()` | `5c3482b` 第幾次 SIGINT 才停 |
|---|---|---|
| 0 Hz | 都一樣 | 1、1、1 |
| 10 Hz | 都一樣 | 8 次後仍在執行（6/6） |
| 100 Hz | 沒有 | 8 次後仍在執行 2 次、第 5 次停 1 次 |
| 100 Hz | 有 | 8 次後仍在執行（3/3） |

另外在同一行程內送 60 次，有 `decode` 時被吃掉 60 次，沒有時 0 次。

- 影響：操作人員按 Ctrl-C 或 launch 送 SIGINT 時，程式繼續執行命令。`SystemExit` 等由訊號處理丟出的例外也一樣。只影響在主執行緒呼叫 `receive(..., decode)` 的 Python 程式；C++ API 與 gateway 不經過這段。
- 這段程式在 `da380ac` 就有，不是這次的差異引入。
- 建議：只清除 `Exception` 的子類別，其他例外中止 `receive()` 並傳回呼叫端。在容器內的複本試修後，18/18 都在第 1 次 SIGINT 停止，其他 Python 探針也都通過；試修內容在 `inside.sh` 的 `sigint_fixed`。
- 重現：`./run.sh 5c3482b sigint`、`./run.sh 5c3482b python`。

## 低度與資訊項（不擋合併）

- **L1（低，PROVEN）** `python.cpp:180`、`:127` 把秒數乘 1000 轉成 `int`，沒有檢查範圍。`receive(float('inf'))`、`nan` 或約 214.7 萬秒以上會立刻返回，0.2 秒內 26 萬次，呼叫端迴圈會占滿一顆 CPU。這種轉換在 C++ 是未定義行為。建議限制範圍並拒絕 `nan`。
- **I1（資訊，未測）** `ring.cpp:56` 會以可讀寫方式開啟接收端指定的 `/proc/<pid>/fd/<n>`，確認種類之前就已開啟。名稱受接收端的 ML-DSA-44 簽章保護，只有已受信任的接收端能指定；操作端以 root 執行時可碰到的範圍較大。加上 `O_NOCTTY` 較穩妥。
- **I2（資訊）** `python.cpp:233-242` 沒有攔截 `std::bad_alloc`，記憶體耗盡時會終止程式。只由程式碼看出。

## 沒有找到問題的部分

**`Ring::attach`（`ring.cpp:48-72`）**，ASan/UBSan 建置，沒有報告：
- 30 萬個變造名稱沒有連到 id 不符的對象；2 萬個隨機 id 都能連上，包含以空白開頭的。
- 沒有封住大小、大小不符、唯讀、id 不符、管線、socket、一般檔、目錄、裝置：都拒絕，也不會停住。
- 連上後對方不能縮小檔案，所以不會 SIGBUS。
- 其他使用者就算知道完整名稱也連不上（root 與一般使用者的 ring 各試一次）。
- 另一執行緒任意改寫內容 8 秒，讀取約 1,600 萬次，沒有越界，單次最長 1.18 ms。能這樣改寫的只有同一使用者。

**`Predictor` 與 `Rehearsal`（`predictor.hpp`）**，UBSan 建置，沒有報告：
- 9 萬條任意到達序列、2,200 萬個視窗，沒有溢位，也沒有超過 `spin_budget` 的上限。`spin_budget` 0.2 時，最壞情況輪詢占 25.5% 的時間；設為 1.0 時可達 97.7%。這是單一 session 的數字，多個受信任的操作端會累加。
- `arrived()` 只在命令通過全部檢查後呼叫（`receiver.cpp:311`），沒有金鑰的人推不動它。
- 輪詢與否只影響等待方式。封包在兩種模式都會讀取，由程式碼判斷不會因此漏收。
- `Rehearsal` 只用固定的拋棄式金鑰，不碰 session 狀態。

**`python.cpp` 的新欄位與 `verify_one_time_keys`**：
- 126 種長度組合都回傳 `False`，型別或個數錯誤都丟 `TypeError`。長度由 `crypto.cpp:166` 檢查。
- `stats()` 的格式字串與 10 組參數相符。22 萬次呼叫後 RSS 只增加 12 KiB，參考計數不變。
- `decode` 丟例外、接收途中由另一執行緒 `close()`，都沒有當機。

## 公開執行記錄中的金鑰

查了 `tunnel-bench.yml` 全部 6 次執行的日誌。

- **有印出部分金鑰（PROVEN）**：4 次執行（`51525459143`、`51529084492`、`51532545942`、`51534424535`）的「Check what is visible on the link」步驟，各印出 2 把 IPsec ESP 金鑰的前 136 bits。每把是 256-bit AES 金鑰加 32-bit salt，所以沒有印出完整金鑰。另外 2 次（失敗與取消）沒有印出。
- **都是該次執行臨時產生的**：由 `ipsec_setup.sh` 在 runner 的容器內以 IKEv2 協商，身分金鑰也在同一腳本用 `pki --gen` 產生。容器隨 runner 結束而消失，不用於任何實際部署。
- 流量只有測試命令。日誌內的 RAW 量測資料已解開檢查，沒有像金鑰的字串；日誌也沒有私鑰。
- `425ac16` 已改為遮罩整段。不需要更換任何金鑰；若想清除，可由 repo 擁有者刪除這 4 次執行的日誌。
- **未執行**：6 個 artifact 的內容沒有下載成功，網路規則不允許該主機。由 workflow 判斷，印出金鑰的步驟沒有寫進 artifact。

## 未執行

arm64、實機、`Rehearsal` 對量測數字的影響、`ptrace_scope` 或容器間共用 PID namespace 的組合。

## 重現

先執行 `../one-time/build.sh 5c3482b`，再執行 `./run.sh 5c3482b <ring|predictor|python|sigint|sigint_fixed>`。原始輸出在 `results/`。
