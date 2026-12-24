# Message Spec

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

Field semantics:

- `command`: protected `geometry_msgs/Twist`
- `payload_version`: fixed to `1` in v1
- `payload_schema`: fixed to `ros2_pqc.twist.v1` in v1
- `source_stamp`: time of signing, not the time the operator sent the raw command
- `sequence`: increasing signer-side number, `max(previous + 1, current time in ns)`. It does not start at 0, is not contiguous, and is not a message count
- `ttl_ms`: maximum acceptable age at the verifier
- `source_id`: command source identity
- `key_id`: key identity in the trust store
- `sig_scheme`: v1 uses `SIG_SCHEME_ML_DSA_44`
- `hash_scheme`: v1 uses `HASH_SCHEME_SHA256`
- `payload_digest`: SHA-256 digest of the canonical bytes
- `signature`: ML-DSA-44 signature over the digest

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

Rules:

- the verifier must publish one `VerificationEvent` for every received `SignedTwist`
- `result_code == RESULT_OK` means `ok=true`
- `result_code != RESULT_OK` means `ok=false`
- `reason` is a debug string only
- `source_id` and `key_id` hold at most 256 characters and `reason` 1024; longer text is cut and ends in `…`. Control and other invisible characters become `U+FFFD`
- a packet that cannot be decoded as `SignedTwist` is dropped by ROS 2 before the node sees it, so it has no event
- benchmark and statistics should depend on `result_code`
- `age_ns` is the age when the message was received, and `0` for a timestamp in the future

## Canonical Payload

v1 uses deterministic binary encoding. It does not use JSON and does not use raw ROS serialization.

Field order:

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

The current implementation uses little-endian binary packing:

- string: `uint32 length` + UTF-8 bytes
- integer: fixed-width little-endian
- float: IEEE-754 double little-endian

`topic_name` is a name agreed between signer and verifier, not the topic a message arrived on. For nodes in a namespace it is
prefixed with `command_scope` (default: the node namespace), for example `/robot_a/cmd_vel/raw`. In the root namespace it
stays `/cmd_vel/raw`.

## Acceptance Rules

A message with a valid signature is `RESULT_OK` only if all of these hold:

| Rule | Otherwise |
|---|---|
| `source_stamp.sec` is not negative and `source_stamp.nanosec` is below 1,000,000,000. Checked before the key lookup | `RESULT_SCHEMA_ERROR` |
| All six velocity values are finite. Checked before the key lookup; the signer refuses them too | `RESULT_SCHEMA_ERROR` |
| `now - source_stamp <= min(ttl_ms, max_ttl_ms)`, where `now` is read after the signature check and `max_ttl_ms` is a verifier parameter (default 1000) | `RESULT_EXPIRED` |
| `source_stamp - now <= max_future_skew_ms` (default 100) | `RESULT_EXPIRED` |
| `source_stamp` is later than the moment the verifier became ready, and later than the time reached before the last backward clock step plus `max_future_skew_ms` | `RESULT_EXPIRED` |
| `sequence` is greater than every accepted one for the same `(source_id, key_id)` (`replay_window_size: 1`) | `RESULT_REPLAY` |

A correctly signed command refused because `source_stamp` is ahead still uses up its `sequence`. No other refused command does.

A `replay_window_size` above 1 accepts reordered commands. An older "go" can then run after a newer "stop", so do not use it for
velocity commands.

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

Only `RESULT_OK` publishes `/cmd_vel/verified`.
