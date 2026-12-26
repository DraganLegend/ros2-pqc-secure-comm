真的 Nav2 1.3.14（conda `robostack-jazzy`、`nav2_loopback_sim`、沒有 SROS2）的錄製，2026-12-26 由複核串完成。沒有修改。

- `cancel-default.json`：行進中取消，`velocity_smoother` 用預設減速度 -2.5。
- `cancel-slow.json`：同上，減速度 -0.5。
- `kill.json`：行進中只對 `bt_navigator` 執行 `kill -9`。

每一筆是 `[單調時鐘秒數, 種類, ...]`：`status` 是 action 的目標狀態（2 進行中、3 取消中、4 以上已結束），`cmd_vel*` 是前進與旋轉速度，`accepted` 是目標編號的前 8 碼，`mark` 是取消或 `kill` 的時刻。
