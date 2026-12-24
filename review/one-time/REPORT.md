# 一次性簽章審查

- 對象：`claude/project-thread-oycu3v` @ `0977b86`。`src/` 與 `e107d39` 相同，映像以 `e107d39` 建置。行號都指 `src/ros2_pqc_fast/src/`。
- 範圍：`one_time.*`、`sender.cpp`，以及 `receiver.cpp` 的 `accept`、`on_keys`、`write_one_time`、`expire`。IPsec、延遲量測與證據格式不在範圍內。
- 環境：雲端 amd64 容器，單機 loopback。除特別註明外，每個情境執行一次。產品既有測試 67 項通過。

## 複驗：`5c3482b`（2026-12-24）

**F1 至 F5 都已修好，沒有發現必須再改 `src/` 的問題。** 以下各節是對 `0977b86` 的原始結果，保留不改。

| 項目 | 複驗結果（PROVEN 限於列出的情境） |
|---|---|
| F1 | 惡意操作端情境 5 次，UDP 執行 580 筆、共享記憶體 954 筆，證據缺 0。處理命令途中撤銷金鑰、應用程式停 2.5 秒與 9 秒各一次，也缺 0 |
| F2 | 起點不對齊的重疊批次、同起點的假批次都被拒收；真批次的命令可執行也可驗證。對齊的 1,100 批灌送在 1024 批停下，證據可驗證 |
| F3 | `spin` 在 20 kHz 與不限速時，回報成功但沒送出為 0（原為 773 與 766,596） |
| F4 | 驗章停 800 ms 的命令改記為 `expired`，沒有交出 |
| F5 | 接收端重複使用同一 id 時，兩筆簽章用的是不同金鑰 |
| 重用 | 595,553 筆簽章沒有重複使用金鑰 |

- F1 的競爭條件：`accept()` 先加 `delivered` 再讀 `closed`，`expire()` 先設 `closed` 再比對，兩者都是循序一致的 atomic，所以至少有一方會看到對方。由程式碼判斷成立。
- Sanitizer：接收端在 F1 情境下，ASan/UBSan 執行 446 筆、TSan 執行 578 筆，都沒有報告，證據也沒有缺。操作端 TSan 48,173 筆簽章，沒有報告。
- TSan 必須連結 `clockwait.c`。GCC 11 的 TSan 沒有攔截 `pthread_cond_clockwait`；不加時接收端會出現一百多件 `data race`，加上後為 0，屬於誤報。

剩餘事項（都不擋量測）：
- 程式被強制終止或斷電時，最後數秒的證據會遺失。作者已寫入文件，未修；本次沒有實測遺失多少。
- F3 只剩很窄的窗口：命令放進 mailbox 後、送出前，session 剛好失效或換成沒有金鑰的新 session，仍會回報成功。只由程式碼判斷，沒有重現。
- `table_owner` 會讓舊 session 的金鑰多留在記憶體，直到下一次準備預備表。只由程式碼看出，資訊項。
- 偽造 KEYS 灌送沒有對 `5c3482b` 重跑。

重現：`./build.sh 5c3482b`，再執行 `./run.sh 5c3482b drop_evidence revoke revoke_long overlap key_flood rate stall sameid reuse vector robot_tsan tsan`。輸出在 `results/5c3482b/`。

## 對作者四點主張的裁決

| 主張 | 裁決 |
|---|---|
| 同一把金鑰不會簽兩筆不同的命令 | 正常使用下未能推翻。F5 有一個人工安排時序的反例，實際可達性 NOT PROVEN |
| 沒有有效一次性簽章的命令不會交給 callback | 未能推翻 |
| 每筆已執行的命令都能只憑操作端公鑰驗證 | **推翻**（F1、F2） |
| 金鑰用完時 `send()` 回傳 false | `block`、`predict` 成立；`spin` **有例外**（F3） |

## 發現

### F1（中，PROVEN）session 關閉後才交接的命令沒有證據
`receiver.cpp:162-170` 在下一次 `receive()` 才把已執行的命令交給 worker。`receiver.cpp:717-735` 卻先寫完現有紀錄並把關閉的 session 移出 `addresses`，之後才到的紀錄不會被寫出。

| 情境 | 執行 | 缺少證據 |
|---|---|---|
| 惡意操作端先送錯誤稽核簽章再送命令，UDP，30 回合 | 200 | 74 |
| 同上，共享記憶體，30 回合 | 357 | 78 |
| 誠實操作端，處理命令途中被撤銷金鑰 | 200 | 1 |

影響：操作端可以重新連線並重複，事後否認這些命令。機器人仍只執行經過簽章的命令。
重現：`run.sh e107d39 drop_evidence revoke`。建議：session 移除前等 reader 交出最後一筆，或讓 worker 也處理已關閉 session 的紀錄。

### F2（中，PROVEN，`e107d39` 新引入）重疊的金鑰批次讓證據失效
`receiver.cpp:614-616` 依 `first` 排序，但第 596 行沒有拒絕重疊或沒有對齊的批次。操作端先公布真的 1033 起、再公布假的 1001 起，用 1040 簽命令：第 611 行保留真的金鑰，所以命令會執行；`write_one_time`（第 660 行）卻取到假的批次。產品的 `check_log` 回報 `command 1040 was not signed`。同一情境在 `2554cbc` 可以驗證。
重現：`run.sh e107d39 overlap`。建議：只接受 `first` 對齊 64 且未出現過的批次。

### F3（低至中，PROVEN）`spin` 模式會回傳 true 但沒有送出
`sender.cpp:92-93` 把命令放進 mailbox 就回傳 true，之後第 118 行因金鑰用完而拒絕，結果沒有傳回。20 kHz：60,000 次呼叫有 773 次；不限速：766,596 次。1 kHz 與 5 kHz 為 0，`block` 與 `predict` 為 0。與 `docs/fast_channel_zh.md` 的說明不符，最後一筆停止命令可能被當成已送出。
重現：`run.sh e107d39 rate`。

### F4（低，PROVEN）驗章後沒有再檢查 TTL
`receiver.cpp:265` 在解密與驗章前讀時鐘，之後不再讀。以 `stall.c` 讓驗章停 800 ms、`ttl_ms` 500，命令仍會交出，`2554cbc` 上回報的 age 為 1.5 ms。整理版 Python 在驗章後會重讀，所以相對它是退步。需要行程剛好在這段時間被暫停，沒有找到遠端觸發方式。
重現：`run.sh e107d39 stall`。

### F5（低；程式碼缺陷 PROVEN，實際可達性 NOT PROVEN）預備表以接收端選的編號辨認
`sender.cpp:123`、`:195` 比對 `table_session == s->id`，而 id 由接收端決定。白箱安排「舊 session 只用過第 1 把、被重設、新 session 的 id 相同」後，舊金鑰簽了兩筆不同內容。若舊 session 仍在，`on_control` 會挑到舊的，因此需要中間經過重設。建議改用本地編號或 session 指標，並在重設時清空表。
重現：`run.sh e107d39 sameid`。

## 未能推翻的部分

- **一般重用**：6 執行緒、每秒換鑰、三種等待方式，UDP 229,017 筆、共享記憶體 276,017 筆簽章，沒有任何金鑰簽過兩筆。
- **演算法**：另寫的 RFC 8554 驗證 6/6 通過；改動任一 byte 後都不通過。
- **金鑰批次灌爆**：`2554cbc` 可把舊批次擠掉而失去證據；`e107d39` 改為拒收，證據可驗證。已修好。
- **沒有金鑰者灌送偽造的 KEYS**（約 70 至 86 萬個/s）：沒有命令被錯誤執行。4 次中有 2 次在 1 kHz 下連續約 60 筆回傳 false，沒有灌送的 6 次為 0。方向安全，原因 NOT PROVEN。
- **重放**：計數器在驗章前就用掉，`replayed` 檢查仍在（`receiver.cpp:267`、`:273`）。本次沒有另做重放攻擊，只由程式碼判斷並靠產品測試。
- **ThreadSanitizer**：3 件 `double lock` 為誤報。同一編譯器對一支沒有錯誤的最小程式（`condition_variable::wait_for`）也報相同問題（`tsan_known`）。作者提到的 `_dl_deallocate_tls` 沒有查。

## 未執行

- 記憶體快照還原（VM snapshot、CRIU）：私鑰會隨之還原，由程式碼判斷會重用。文件應提醒。
- 重啟與當機後的重用：由程式碼判斷不會，因為私鑰只在記憶體且每次隨機；沒有實測。
- 接收端被 SIGKILL 時尚未寫出的證據（預期會遺失）、實機、arm64、跨主機。
- `Table.nodes` 含私鑰鏈起點，用後沒有抹除；只由程式碼看出。

## 重現

`./build.sh e107d39`，再執行 `./run.sh e107d39 <情境>`。原始輸出在 `results/`。金鑰只在容器內產生。
