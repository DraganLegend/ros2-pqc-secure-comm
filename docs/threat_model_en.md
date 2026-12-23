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
A command refused for being ahead still uses up its sequence, so it cannot be replayed once its time comes.

When the system clock steps back by more than `max_future_skew_ms`, everything signed before the time already reached (plus
`max_future_skew_ms`) is refused.

The signer drops raw commands that spent more than `ttl_ms` in DDS and its queue, based on the DDS source timestamp. The
publisher supplies that time unsigned, so this guards against delay, not forgery. A commander on another host needs a
synchronized clock too: if it is slow by more than `ttl_ms`, every command is dropped; if it is fast, that much delay goes unnoticed.

### Stops Caused by Clock Errors, and Recovery

When clocks disagree, a node cannot tell a new command from an old one that was held back, so it refuses both:

| Situation | Stopped for | Recovery |
|---|---|---|
| Commander clock slow by more than `ttl_ms` | until synchronized | correct the commander clock |
| Verifier clock steps back D seconds, including "D seconds ahead for a while, then corrected" | about D seconds | check the clock, then restart the verifier. If `clock_state_path` is set, delete that file first. If the signer runs on the same host, restart **only the verifier**; after a full reboot use a new `key_id` |
| Signer clock D seconds ahead | until synchronized | correct the clock; do not restart the signer |
| Signer clock D seconds ahead, corrected, then signer restarted | about D seconds | use a new `key_id` and remove the old one from the trust store. This is the safest way |

Restarting the verifier also ends the last kind of stop, but it forgets used sequences. Commands recorded while the signer was
ahead could then run once their time comes, so change the `key_id` if that is a concern. The same applies when signer and verifier share a host whose clock ran ahead for a
while: if both restart, commands recorded during that time may run.

When the verifier clock is D seconds behind, normal commands look like they come from the future. The log then says the signer
is ahead, but the verifier clock may be the slow one, so check both. If a host that has not synchronized after boot receives a
replayed old recording, normal commands stop until it synchronizes.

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

- With both clocks within the limit, a held-back command can be accepted up to `ttl_ms` + 200 ms after signing (100 ms of signer
  lead plus 100 ms of undetected backward steps). A raw command may also wait `ttl_ms` before signing, so the time from operator
  to execution can approach `2 * ttl_ms` + 200 ms.
- If the signer clock is F seconds ahead and a command is held back so that the verifier never receives it or a newer one, that
  command can run about F seconds later. The verifier has no way to know about it.
- After a stall, queued commands older than `ttl_ms` are dropped, including a final stop command. The motor side needs its own
  timeout.
- A restarted verifier cannot notice that the clock went back while it was stopped, so commands recorded before can be replayed.
  A platform whose clock is behind at boot must synchronize before starting. `clock_state_path` makes it remember the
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
