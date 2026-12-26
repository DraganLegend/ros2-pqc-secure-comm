真的 Nav2 1.3.14（conda `robostack-jazzy`、`nav2_loopback_sim`）的錄製，2026-12-26。前三個由複核串完成，沒有 SROS2，沒有修改。後兩個由步驟 1 的測試串完成，SROS2 `Enforce`；只取需要的時段與欄位，數字四捨五入。

- `cancel-default.json`：行進中取消，`velocity_smoother` 用預設減速度 -2.5。
- `cancel-slow.json`：同上，減速度 -0.5。
- `kill.json`：行進中只對 `bt_navigator` 執行 `kill -9`。
- `goes-on.json`：剛接受就取消，而且 controller 剛好停頓 0.08 秒；目標結束後 `follow_path` 才開始，一直開到抵達。6 次。
- `crash.json`：同 `kill.json`，10 次，包括控制器再開 13.4 秒的那次。

每一筆是 `[單調時鐘秒數, 種類, ...]`：`status` 是 action 的目標狀態（2 進行中、3 取消中、4 以上已結束），`cmd_vel*` 是前進與旋轉速度，`accepted` 是目標編號的前 8 碼，`mark` 是取消或 `kill` 的時刻。
