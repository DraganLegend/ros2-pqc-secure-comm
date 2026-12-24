# 修復的驗收測試

`tests/findings/` 確認發現不再重現；這裡測試修復時自行採用的規則，以及 SROS2 設定能否擋下應用層擋不了的攻擊。

```bash
review/env/setup.sh                    # 只需一次，建立映像
tests/fixes/run.sh                     # 全部，約 2.5 分鐘
tests/fixes/run.sh -k 'not p1_'        # 只跑規則測試，約 30 秒
tests/fixes/run.sh -k p1_              # 只跑 SROS2 攻擊測試
```

跑 `p1_15` 灌送測試時，不要在同一台機器跑其他工作。CPU 被佔用時灌送速率不足，未啟用安全的對照組不會遺失命令，
測試會以 `HarnessError` 失敗，結果不可採信。

| 檔案 | 內容 |
|---|---|
| `test_rules.py` | 時鐘倒退與恢復、signer 序號、`command_scope`、trust store 重載、`clock_state_path`、TTL 上限、啟動時缺檔、事件內容、金鑰工具、一對多的群組與跨機器人重放 |
| `test_nodes.py` | 以執行檔確認參數不可變更、第二個 verified 發佈者會有警告；一對多時每台各執行一次，只有意外的重複會報錯；閒置時收到一次 SIGTERM 就會結束（以 `late_shutdown.c` 使 rclpy 的關閉競爭必定發生） |
| `test_sros2.py` | 沒有憑證或只有 consumer 憑證的攻擊者，嘗試發佈 raw 與 verified、灌送 signed、呼叫參數服務；一台機器人的憑證不能輸出到另一台 |

SROS2 測試的「沒有憑證」每一項都先在未啟用安全時跑一次，確認攻擊本身有效。持有 consumer 憑證的攻擊者必須先收到
`/cmd_vel/verified`，證明它確實加入了網路。只測單機、Fast DDS、UDP；跨主機與其他 DDS 實作未執行。
