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

`age_ns` in the event is the age on arrival:

```text
age_ns = verifier_receive_time_ns - source_stamp_ns
```

The verifier reads the clock again after the signature check, so a stall during processing counts. If that age exceeds
`min(ttl_ms, max_ttl_ms)`, the result is `RESULT_EXPIRED`. `max_ttl_ms` (default 1000) is a verifier
parameter that limits the damage of a misconfigured signer; raise it too if the signer needs a longer TTL. A timestamp more than `max_future_skew_ms` ahead of the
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
| Verifier clock steps back D seconds, including "D seconds ahead for a while, then corrected" | about D seconds | check the clock, stop the verifier, delete its clock state file (the startup log names it) and start it again. If the signer runs on the same host, restart **only the verifier**; after a full reboot also use a new `key_id` |
| Signer clock D seconds ahead | until synchronized | correct the clock; do not restart the signer. `app_sig.launch.py` restarts it automatically if it crashes, which leads to the next row |
| Signer clock D seconds ahead, corrected, then signer restarted | about D seconds | use a new `key_id` and remove the old one from the trust store. This is the safest way |

Restarting the verifier also ends the last kind of stop, but it forgets used sequences. Commands recorded while the signer was
ahead could then run once their time comes, so change the `key_id` if that is a concern. The same applies when signer and verifier share a host whose clock ran ahead for a
while: if both restart and the clock state file is deleted, commands recorded during that time may run.

When the verifier clock is D seconds behind, normal commands look like they come from the future. The log names
both possible causes, so check both. If a host that has not synchronized after boot receives a
replayed old recording, normal commands stop until it synchronizes.

### Robots Without a Clock Battery or Network Time

The clock of such a robot returns to an earlier time at every boot. The verifier cannot tell this from an attack that replays old
commands after a step back, so **after every boot it refuses all commands until the clock passes the latest time it ever reached**.
A robot that runs about equally long each time may never move. In this order:

1. Add a clock battery, or synchronize the clock before starting.
2. Only if neither is possible, turn the check off with an empty `clock_state_path`. Whoever recorded network traffic can then replay
   earlier commands after a reboot.

Leave it on for every other robot.

### Namespace

Signatures are bound to `command_scope`: `/robot_b` refuses a command for `/robot_a`. Robots with the same scope, including two
in the root namespace, still accept each other's commands if they share a key.

### One Signer, Several Robots

One signer can command several robots. Two verifier parameters tell them apart; both default to the node namespace:

| Parameter | Meaning | Value |
|---|---|---|
| `command_scope` | whose commands are accepted; covered by the signature | the same for the signer and all verifiers of a group |
| `robot_id` | the output of this robot | different on every robot. Commands go to `/<robot_id>/cmd_vel/verified`, events to `/<robot_id>/pqc/verify_event` |

- **Intended robots** have separate outputs. They do not run each other's commands and no error is logged.
- **An accidental duplicate** puts a second publisher on one output. The verifier logs an error but keeps running; otherwise any
  node could stop it by adding a publisher.
- Robots on one DDS domain without a `robot_id` share one output, so each runs the commands of every verifier.

To command a single robot, give each its own raw topic and signer: set `topic_name` of the signer and the verifier to, for example,
`/robot1/cmd_vel/raw`. A signer namespace alone is not enough, because all signers subscribe to `/cmd_vel/raw` by default.

Replay across robots (a command for A is captured and sent to B):

- Different group or different `topic_name`: B refuses it, even with a shared key.
- Same group: B was meant to run it, so it is accepted, but only once and only before it expires. Each robot remembers used
  sequences on its own. Someone who controls the network can make some robots receive a command late or never, so a group must not
  rely on moving in step.
- The signature does not cover `robot_id`. Never sign a command meant for one robot with a group scope.

Use different keys for different purposes or operators. Every robot clock must agree with the signer within 100 ms.

### Parameters

Both nodes refuse every parameter change after startup, including `use_sim_time`. Restart the node to change one.

### Trust Store

The verifier checks the file once per second, so disabling or removing a key takes effect in about one second. If the file is
unreadable or invalid, no key is trusted until it is fixed. A duplicate `(source_id, key_id)`, an unknown field, or an `enabled`
value that is not a boolean is an error. Use a new `key_id` when you replace a key.
The same holds if the file is missing at startup; commands are accepted about one second after it appears. A signer without its
private key also retries every second and signs nothing meanwhile.

The nodes log a warning, but keep running, if other users can write the store, an enabled public key or their directories, or
can read the private key.

### Node Crashes

`app_sig.launch.py` restarts the signer about one second after it exits, even after a clean exit. It does not restart the verifier, because a restart
forgets used sequences. The verifier never sends a stop command on its own when commands cease, so the motor side still needs
its own timeout.

**Do not kill the signer to stop the robot.** Once it restarts, the robot moves again if anything still publishes `/cmd_vel/raw`.
Send a stop command or stop the whole launch.

## Known Limits

- With both clocks within the limit, a held-back command can be accepted up to `ttl_ms` + 200 ms after signing (100 ms of signer
  lead plus 100 ms of undetected backward steps). A raw command may also wait `ttl_ms` before signing, so the time from operator
  to execution can approach `2 * ttl_ms` + 200 ms.
- If the signer clock is F seconds ahead and a command is held back so that the verifier never receives it or a newer one, that
  command can run about F seconds later. The verifier has no way to know about it.
- After a stall, queued commands older than `ttl_ms` are dropped, including a final stop command. The motor side needs its own
  timeout.
- A restarted verifier relies on its clock state file to notice that the clock went back while it was stopped. The
  gap is the save interval (one second) plus the time the disk needs. The file is in `~/.ros/ros2_pqc/` (or under `ROS_HOME`) and is written every second.
  A command that arrives during the write is delayed: about 0.5 ms at the median and at most about 1.0 ms observed on a cloud host, with
  none lost. SD cards and eMMC were not measured. If it cannot be written, is
  lost or damaged (an error is logged), or sits in a container that is recreated (including `docker run --rm`), commands recorded
  before the step can be replayed. The file name depends on `robot_id` and `ROS_DOMAIN_ID`. Two verifiers whose outputs differ only by a
  ROS remapping share one file; use `robot_id` or separate paths instead. `clock_state_path` moves the
  file; an empty value turns it off. It is not used by default with simulated time.
- With `use_sim_time: true`, whoever publishes `/clock` controls the TTL. Use it for simulation only.
- Two verifiers with the same `robot_id` publish every command twice. The verifier only logs an error.
- `header` is not signed; do not base decisions on it.
- Whoever can rewrite packets can append a NUL and arbitrary bytes to string fields. ROS 2 cuts them off while decoding and the
  signature stays valid. The command, time and sequence are unaffected.
- Signatures carry no purpose label (domain separation), so never use this private key in another protocol.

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
