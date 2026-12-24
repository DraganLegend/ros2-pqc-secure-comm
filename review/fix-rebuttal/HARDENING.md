# 反駁 `1ded93d`：時鐘、重放視窗與自動重啟

日期 2026-12-24。對象是 `claude/security-hardening-v1` 的 `17e626d`、`1ded93d`，對照組為 `9eae1b2`（`src/` 與 `c965a7e` 相同）。
沒有修改產品程式碼或對方的分支。

## 結論

- 五項改動都無法推翻，**沒有發現必須改 `src/` 的問題**。
- 先前修好的時鐘與繞過問題沒有退步。
- 有兩項低度的文件缺口（A1、A2）與一項既有的資訊項（A3），都不影響 A/B。

「模擬時鐘」不經 DDS，直接呼叫真實節點物件；「端到端」是真實行程與 DDS。

## 五項改動

行號以 `1ded93d` 為準。`V`＝`src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py`，`S`＝`src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py`。

| 改動 | 嘗試推翻的方式 | `9eae1b2` | `1ded93d` | 裁決 |
|---|---|---|---|---|
| 驗章後讀時鐘（`V:247`） | 驗章期間停頓 501 ms、5 s，`ttl_ms` 500 | OK | EXPIRED | 維持，PROVEN（模擬時鐘） |
| 倒退檢查移到驗章之後 | 驗章期間倒退 5 s；倒退後先灌無效簽章再送舊命令 | EXPIRED | EXPIRED | 沒有新繞過，PROVEN（模擬時鐘） |
| `max_ttl_ms`（`V:255`） | signer 的 `ttl_ms` 設為 5000 與 2^32−1 | 4 s、60 s 的舊命令仍可通過 | 1.01 s 起 EXPIRED | 維持，PROVEN（模擬時鐘） |
| 重放視窗改寫（`replay_window.py:22`） | 與定義逐筆比對：窮舉 2,823,576 次、隨機 57,600 次，含接近 2^64 的值 | 不一致 0 | 不一致 0 | 語意相同，PROVEN（測試範圍內） |
| 同上，成本 | window 1／64／100000 | 0.7／1.5／10.7 us | 皆約 0.5 us | 維持，PROVEN |
| signer 自動重啟（`app_sig.launch.py:34`） | 以 50 Hz 送命令，SIGKILL 與 SIGTERM 交替，共 32 次 | 不會重啟 | 每次都恢復 | 維持，PROVEN（端到端） |
| 每秒一次的 timer（`S:87`） | 關閉 context 但不喚醒 executor，signer 8 次 | 0/8 離開 | 8/8 在 0.13 至 0.86 s 離開 | 維持，PROVEN（直接觸發機制） |

補充：

- **移到驗章之後的檢查還少了一種停擺。** 時鐘快轉 1 小時約 0.1 秒、期間只收到無效簽章時，舊版會停擺 3605 s，新版 0 s。
  這段期間沒有接受任何命令，所以不需要門檻。
- **自動重啟。** 32 次中停止收到命令 1.3 至 4.1 秒（含約 1 秒的重啟延遲與 DDS 重新配對）。1,522 個驗證事件全部是 OK，
  sequence 嚴格遞增，命令最大延遲 138 ms，沒有執行停機期間累積的舊命令。
  在等待重啟的 1 秒內停止 launch（2 次），沒有行程殘留或重生。
- **關閉。** 閒置時 SIGTERM，signer 360 次、verifier 120 次，全部在 0.4 秒內以結束碼 0 離開。
  舊版未結束的比率本來就只有約 1/360，單看這項數字不能證明有改善；依據是上表直接觸發機制的測試。

## 退步檢查

`run_all.sh`（11 個情境）、`recheck`、`future_seq` 都對 `1ded93d` 重跑。安全判定與 `c965a7e` 逐項相同，包含：

- X1、X2 仍擋下；P1-02、03、04、05、07、08、16、22 的原情境仍為已修好。
- 已接受的停擺（X3 至 X6、Y3、K1、N4）與已揭露的重放（X8 為 20/20、Y4）也仍然存在，沒有變好或變壞。

唯一的差別是 SIGTERM 的結束碼由 1 變成 0，與改動目的相符。

## 其他發現

### A1：文件要求「不要重啟 signer」，但 launch 會自動重啟（低，補文件即可）

- 位置：`docs/threat_model_zh.md` 停擺表的 signer 列，以及 `app_sig.launch.py:34`。
- 同機時鐘曾快 D 秒，校正後依文件只重啟 verifier 可以恢復。之後 signer 若異常結束，會被自動重啟，sequence 回到目前時間，
  命令就全部 REPLAY，最長 D 秒（X4，模擬時鐘；沒有以 launch 做端到端）。
- 舊版在這種情況下 signer 會一直停著，所以不算退步。只是操作者看到的會是「行程活著，但命令全被拒」。
- 建議在該列加一句：使用 `app_sig.launch.py` 時 signer 可能自動重啟；時鐘曾超前就換新的 `key_id`。

### A2：結束 signer 行程不再等於停止命令（低，補文件即可）

以 `kill` 結束 signer，正常結束（結束碼 0）也會在約 1 秒後重生，若有發佈者持續送 raw，機器人會恢復動作（端到端）。
總覽第 4 節已寫明會自動重啟，但威脅模型沒有提醒「不可用結束 signer 當作停車手段」。建議補上，停車應送停止命令或停止整個 launch。

### A3：兩次讀時鐘之間的停頓（資訊，既有行為，不需處理）

- 位置：`V:252`、`V:233`。先讀牆鐘、再讀單調時鐘，中間若停頓超過 100 ms，會被當成時鐘倒退。
- 結果是拒收：那一筆與之後約 100 至 150 ms 內的命令為 EXPIRED，日誌會誤報時鐘倒退。兩個版本相同。
- 停頓不到 100 ms 時不會被發現，age 會少算同樣長度。例如 age 450 ms 加上 90 ms 的停頓仍為 OK。
  任何「先檢查再發佈」的程式都有這種缺口，馬達端仍須有逾時停止。

另有一處文字可一併修正：`docs/threat_model_zh.md` 的公式仍寫 `verifier_receive_time_ns`，但判斷過期已改用驗章後的時間。

## 未執行與限制

- 驗章期間停頓、時鐘倒退與 `max_ttl_ms` 只以模擬時鐘測試，沒有做端到端。
- 新版的延遲影響不在本次範圍，由 A/B 判斷。
- 時間戳正規化、缺檔重試、金鑰工具與事件字串由另一個討論串負責。
- 跨主機、arm64、實機、`use_sim_time: true`：未執行。

`respawn.py` 第一版把 launch 內建示範發佈者的固定值當成自己的命令，誤報極大的延遲；`lostwake.py` 第一版沒有真的關閉 context。
兩者修正後重跑，此處只採用修正後的結果。

## 重現

```bash
cd review/fix-rebuttal
./build.sh 9eae1b2 1ded93d        # 需先執行 review/env/setup.sh
./run.sh 1ded93d hardening        # 模擬時鐘、max_ttl_ms、重放視窗，約 20 秒
./run.sh 1ded93d respawn 11       # 自動重啟；奇數次會在等待重啟時停止 launch
./run.sh 1ded93d lostwake         # 漏掉的關閉喚醒
./run.sh 1ded93d sigterm 60 verifier
./run_all.sh 1ded93d; ./run.sh 1ded93d recheck; ./run.sh 1ded93d future_seq
```

完整輸出在 `results-hardening-2026-12-24.txt`。
