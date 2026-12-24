# 訊息格式

## SignedTwist

`ros2_pqc_interfaces/msg/SignedTwist.msg`

```text
std_msgs/Header header
geometry_msgs/Twist command

uint8 payload_version
string payload_schema

builtin_interfaces/Time source_stamp
uint64 sequence
uint32 ttl_ms

string source_id
string key_id

uint8 sig_scheme
uint8 hash_scheme

uint8 SIG_SCHEME_UNKNOWN=0
uint8 SIG_SCHEME_ML_DSA_44=1

uint8 HASH_SCHEME_UNKNOWN=0
uint8 HASH_SCHEME_SHA256=1

uint8[] payload_digest
uint8[] signature
```

欄位語意：

- `command`: 被保護的 `geometry_msgs/Twist`
- `payload_version`: v1 固定為 `1`
- `payload_schema`: v1 固定為 `ros2_pqc.twist.v1`
- `source_stamp`: signer 產生簽章時的時間，不是操作端送出 raw 命令的時間
- `sequence`: signer 端遞增序號，等於 `max(上一號 + 1, 目前時間的 ns)`。不從 0 開始、不連續，也不能當成筆數
- `ttl_ms`: verifier 可接受的最大 age
- `source_id`: 命令來源識別
- `key_id`: trust store 中的 key 識別
- `sig_scheme`: v1 使用 `SIG_SCHEME_ML_DSA_44`
- `hash_scheme`: v1 使用 `HASH_SCHEME_SHA256`
- `payload_digest`: canonical bytes 的 SHA-256 digest
- `signature`: 對 digest 的 ML-DSA-44 signature

## VerificationEvent

`ros2_pqc_interfaces/msg/VerificationEvent.msg`

```text
std_msgs/Header header

bool ok
uint8 result_code
string reason

string source_id
string key_id
uint64 sequence

uint64 verify_ns
uint64 age_ns

uint8 RESULT_OK=0
uint8 RESULT_SCHEMA_ERROR=1
uint8 RESULT_ALG_UNSUPPORTED=2
uint8 RESULT_DIGEST_MISMATCH=3
uint8 RESULT_SIG_INVALID=4
uint8 RESULT_REPLAY=5
uint8 RESULT_EXPIRED=6
uint8 RESULT_KEY_NOT_TRUSTED=7
uint8 RESULT_INTERNAL_ERROR=8
```

規則：

- verifier 每次收到 `SignedTwist` 都必須發出一筆 `VerificationEvent`
- `result_code == RESULT_OK` 時 `ok=true`
- `result_code != RESULT_OK` 時 `ok=false`
- `reason` 只作為 debug 字串
- `source_id` 與 `key_id` 最長 256 字元，`reason` 最長 1024 字元；過長時截短並以 `…` 結尾。控制字元與其他不可見字元換成 `U+FFFD`
- 封包無法解碼成 `SignedTwist` 時，ROS 2 在節點收到之前就丟棄，因此沒有事件
- benchmark 與統計應依賴 `result_code`
- `age_ns` 是收到訊息時的 age；時間戳位於未來時回報 `0`

## Canonical Payload

v1 使用 deterministic binary encoding，不使用 JSON，不使用 raw ROS serialization。

欄位順序：

```text
payload_version
payload_schema
topic_name
source_id
key_id
source_stamp_ns
sequence
ttl_ms
linear.x
linear.y
linear.z
angular.x
angular.y
angular.z
```

目前實作使用 little-endian binary packing：

- string: `uint32 length` + UTF-8 bytes
- integer: fixed-width little-endian
- float: IEEE-754 double little-endian

`topic_name` 是 signer 與 verifier 約定的名稱，不是實際收到訊息的 topic。節點有 namespace 時，前面會加上
`command_scope`（預設為節點的 namespace），例如 `/robot_a/cmd_vel/raw`。根 namespace 維持 `/cmd_vel/raw`。

## 接受條件

簽章正確之後，還要全部符合下列條件才會是 `RESULT_OK`：

| 條件 | 不符合時 |
|---|---|
| `source_stamp` 的 `sec` 不為負，`nanosec` 小於 1,000,000,000。這項在查詢金鑰之前檢查 | `RESULT_SCHEMA_ERROR` |
| 六個速度值都是有限值。這項在查詢金鑰之前檢查；signer 也不會簽 | `RESULT_SCHEMA_ERROR` |
| `now - source_stamp <= min(ttl_ms, max_ttl_ms)`，`now` 是驗章完成後的時間，`max_ttl_ms` 是 verifier 的參數（預設 1000） | `RESULT_EXPIRED` |
| `source_stamp - now <= max_future_skew_ms`（預設 100） | `RESULT_EXPIRED` |
| `source_stamp` 晚於 verifier 就緒的時刻，也晚於最近一次時鐘倒退前已到達的時間加 `max_future_skew_ms` | `RESULT_EXPIRED` |
| `sequence` 大於同一 `(source_id, key_id)` 接受過的最大值（`replay_window_size: 1`） | `RESULT_REPLAY` |

因 `source_stamp` 領先而被拒的命令，只要簽章正確，就會用掉它的 `sequence`；其他被拒的命令不會。

`replay_window_size` 大於 1 會接受亂序命令，較舊的「前進」可能在較新的「停止」之後執行，不適合速度命令。

## Result Code

```text
0 RESULT_OK
1 RESULT_SCHEMA_ERROR
2 RESULT_ALG_UNSUPPORTED
3 RESULT_DIGEST_MISMATCH
4 RESULT_SIG_INVALID
5 RESULT_REPLAY
6 RESULT_EXPIRED
7 RESULT_KEY_NOT_TRUSTED
8 RESULT_INTERNAL_ERROR
```

只有 `RESULT_OK` 會發佈 `/cmd_vel/verified`。
