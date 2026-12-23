# Threat Model

## Protected Asset

v1 focuses on application-layer protection for ROS 2 command topics, especially the command semantics between `/cmd_vel/raw` and `/cmd_vel/verified`.

Protected goals:

- command integrity
- command source authenticity
- replay protection
- expired command rejection
- observable verification results

## Attacker Capabilities

v1 assumes an attacker may:

- publish forged `SignedTwist` messages
- modify command payloads
- replay old signed commands
- send expired commands
- use an untrusted key id or source id

These need DDS access control and are outside the application-layer protection of v1 (see [SROS2 setup](sros2_en.md)):

- publishing directly to `/cmd_vel/verified`. That topic is unsigned, so consumers cannot tell who sent a command
- publishing directly to `/cmd_vel/raw`. The signer signs for anyone
- flooding `/cmd_vel/signed` to push out legitimate commands

## Protections

### Integrity

The verifier rebuilds the canonical payload, recomputes the SHA-256 digest, and compares it with `payload_digest`. A modified payload causes `RESULT_DIGEST_MISMATCH`.

### Authenticity

The verifier trusts only enabled `(source_id, key_id)` pairs from the static trust store. Signature verification failure causes `RESULT_SIG_INVALID`.

### Replay Protection

Replay state is tracked per `(source_id, key_id)`. Duplicate or stale sequences cause `RESULT_REPLAY`.
By default only a sequence greater than every accepted one passes, so an old command that arrives late is refused too.

Replay state lives in memory. After a restart the verifier refuses everything signed before it became ready, so commands run
before the restart cannot be replayed. It waits `max_future_skew_ms` (default 100 ms) before becoming ready. A restarted signer
continues from the current time, so the verifier does not need a restart as well.

### TTL / Age

The verifier computes:

```text
age_ns = verifier_receive_time_ns - source_stamp_ns
```

If `age_ns > ttl_ms * 1_000_000`, the result is `RESULT_EXPIRED`. A timestamp more than `max_future_skew_ms` ahead of the
verifier is also `RESULT_EXPIRED`, so signer and verifier clocks must agree within 100 ms.

When the system clock steps back by more than `max_future_skew_ms`, everything signed before the time already reached is
refused. A step of D seconds therefore stops legitimate commands for about D seconds. Restarting the verifier resumes them at
once; check first that the clock is right.

The signer drops raw commands that spent more than `ttl_ms` in DDS and its queue, based on the DDS source timestamp. The
publisher supplies that time unsigned, so this guards against delay, not forgery.

### Namespace

Signatures are bound to `command_scope`: `/robot_b` refuses a command for `/robot_a`. Robots with the same scope, including two
in the root namespace, still accept each other's commands if they share a key. Give every robot its own key.

### Parameters

Both nodes refuse every parameter change after startup, including `use_sim_time`. Restart the node to change one.

### Trust Store

The verifier checks the file once per second, so disabling or removing a key takes effect in about one second. If the file is
unreadable or invalid, no key is trusted until it is fixed. A duplicate `(source_id, key_id)`, an unknown field, or an `enabled`
value that is not a boolean is an error. Use a new `key_id` when you replace a key.

## Known Limits

- If the signer clock runs ahead and a message is held back, it can be accepted up to `ttl_ms` + 100 ms after signing. A raw
  command may also wait `ttl_ms` before signing, so the time from operator to execution can approach `2 * ttl_ms` plus clock error.
- A restarted verifier cannot notice that the clock went back while it was stopped. `clock_state_path` makes it remember the
  time, with a gap of up to about one second. It writes to disk synchronously every second, which may lengthen the latency tail,
  so it is off by default.
- With `use_sim_time: true`, whoever publishes `/clock` controls the TTL. Use it for simulation only.
- Two running verifiers publish every command twice. The verifier only logs a warning.
- `header` is not signed; do not base decisions on it.

## Non-Goals

v1 does not protect against:

- payload confidentiality loss
- DDS discovery metadata exposure
- network-level traffic analysis
- private key theft after host compromise
- dynamic key rotation
- Sybil identity management
- denial of service

## Security Notes

- demo keys are for tutorials and tests only.
- the private key must stay on the signer side.
- the trust store should be explicitly managed by the deployer.
- production systems should still use DDS-Security, network isolation, host hardening, and key management.
