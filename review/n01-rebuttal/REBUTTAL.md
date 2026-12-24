# 對 N-01「閒置節點偶爾不回應 SIGTERM」的獨立反駁

對象：`claude/project-thread-xh905u` @ `ed416eb`，`review/phase2-fuzz/`。2026-12-23，產品基準 `b15ff2d`，沒有修改產品程式碼。
使用自寫的 [`probe.py`](probe.py)，不使用對方的 harness。原始輸出：[results-2026-12-23.txt](results-2026-12-23.txt)。

## 裁決：維持現象，修正根因

| 說法 | 裁決 | 狀態 |
|---|---|---|
| 送出 SIGTERM 後節點可能不結束，下一筆訊息會使它結束 | 維持 | PROVEN：未注入延遲時 9/800 次，9 次都在收到訊息後結束 |
| 是測試架或訊號時機造成 | 推翻這個替代解釋 | PROVEN：改用另一套測試架，配對後靜置 0.5 s 才送訊號，仍會發生 |
| 不是 verifier 邏輯造成 | 維持，並有直接證據 | PROVEN：競爭發生在 rclpy 的訊號處理，verifier、signer、最小節點表現相同 |
| 根因是否為 rclpy 的訊號競爭：NOT PROVEN | **修正為 PROVEN** | 限 rclpy 3.3.22、rcl 5.3.13、x86_64 |
| 「剛處理過訊息」時 0/50 | 不能解讀為不會發生 | 樣本不足：發生率約 1% 時，50 次全部正常的機率約 60% |

## 根因

rclpy 的訊號執行緒先觸發 guard condition 喚醒主執行緒，**之後**才呼叫 `rcl_shutdown`：

1. 主執行緒被喚醒，檢查 `context.ok()`（`rclpy/executors.py:684`），此時 context 還沒關閉，所以繼續迴圈。
2. 主執行緒重新進入 `rcl_wait`，沒有逾時。
3. `rcl_shutdown` 這時才完成，而後面沒有第二次喚醒，因此一直等到下一個事件。

以 `LD_PRELOAD` 記錄並延遲 rcl 呼叫（[`shim.c`](shim.c)）：

| SIGTERM，閒置 | plain | verifier | signer |
|---|---:|---:|---:|
| 只記錄，不延遲 | 0/8 卡住 | 0/8 | 0/8 |
| 在 `rcl_shutdown` 前延遲 50 ms | **8/8 卡住** | **8/8** | **8/8** |
| 同樣 50 ms，改放在喚醒之前（對照） | 0/8 | 0/8 | 0/8 |

未注入延遲時，有記錄的 400 次中，4 次卡住全部是「shutdown 完成前已重新進入等待」，396 次正常結束全部不是。
卡住時主執行緒在喚醒後 362 至 391 µs 重新進入等待，`rcl_shutdown` 在 401 至 432 µs 才完成，只差約 33 至 47 µs。

## 自然發生率

| 節點 | 不用 shim | 只記錄的 shim |
|---|---:|---:|
| verifier | 1/200 | 3/200 |
| plain | 4/200 | 1/200 |

合計 9/800（約 1.1%，95% 區間約 0.6% 至 2.1%）。次數太少，不足以比較節點之間的差異；比率也會隨主機與負載改變。

## 影響的補充（注入 50 ms 延遲，verifier）

- 卡住後再送一次 SIGTERM，5/5 結束。
- 沒有訊息、也沒有第二次訊號時，再等 20 秒仍未結束，2/2。
- 改送 SIGINT，0/5 卡住。所以這個競爭在此條件下不影響 Ctrl+C。
- 會影響只送一次 SIGTERM 後等待的監管程式，逾時後通常會強制終止。嚴重度「低」維持。

## 未執行

systemd 與 `ros2 launch` 的實際關閉流程、SIGTERM 當下持續有訊息流入、signer 的自然發生率、arm64、其他 RMW、其他 rclpy 版本。
沒有取得 rclpy 的 C++ 原始碼；上述順序由執行時的呼叫紀錄確認，不是由原始碼確認。

## 重現

```bash
review/env/setup.sh                       # 只需一次
review/n01-rebuttal/run.sh cause          # 約 2.5 分鐘
review/n01-rebuttal/run.sh rate 200       # 約 6 分鐘
```

`tests/findings` 的 P1-40 也會送 SIGTERM。遇到這個競爭時會列為 `HARNESS ERROR`，不會誤算成重現。
