# ros2-pqc-secure-comm

Language:
[English](README.md) | [繁體中文](README_zh.md)

![CI](https://github.com/DraganLegend/ros2-pqc-secure-comm/actions/workflows/ci.yml/badge.svg)
![ROS 2](https://img.shields.io/badge/ROS%202-Humble-blue)
![Python](https://img.shields.io/badge/Python-3.x-blue)
![License](https://img.shields.io/badge/License-Apache--2.0-green)

## 🔐 Project Overview

A ROS 2 application-layer secure communication pipeline using post-quantum
signature (ML-DSA-44) to protect control commands.

This project ensures:

- Command integrity (SHA-256 digest)
- Authenticity (ML-DSA signature)
- Replay protection (sequence window)
- Expiration control (TTL validation)
- Measurable latency (benchmark CSV)

It operates at the application layer and does not replace DDS-Security or SROS2.

The repository contains two ways to protect commands. They can be used side by side.

| | Signed pipeline | Low-latency channel (`ros2_pqc_fast`) |
|---|---|---|
| Path | raw → signer → signed → verifier → verified | commander → robot, directly |
| Signature checked before a command runs | ML-DSA-44 per command | One-time signature per command, with keys vouched for by ML-DSA-44 |
| Payload encryption | No | AES-256-GCM, keys from X25519 + ML-KEM-768 |
| Second layer between hosts | Not included | Kernel IPsec, set up separately |
| Setup | Launch files and demo keys | Keys and topics must be configured by hand; nothing is protected until then |

Setup and limits of the low-latency channel: [guide (Traditional Chinese)](docs/fast_channel_zh.md).

### Protect a whole robot: `pqc_fleet` (prototype)

`pqc_fleet secure --name robot_1` is one command that moves every topic, service and action of a host to SROS2 (DDS Security).
Existing nodes need no change, and control commands can use the low-latency channel as well. **SROS2 is not post-quantum.** The
[guide (in Chinese)](docs/one_command_zh.md) lists which traffic has post-quantum protection.

**Once the workspace is sourced, nodes refuse to start on a host that is not set up.** For a demonstration or a benchmark, set
`export ROS_SECURITY_ENABLE=false` before sourcing.

## 🏗 Architecture

![architecture](docs/architecture.png)

The diagram shows the signed pipeline. For the low-latency channel see its
[architecture (Traditional Chinese)](docs/architecture_fast_zh.md).

## 📊 Benchmark Results

### Low-Latency Channel (cloud measurements, 2026-12-24)

One-way latency from just before `publish` to the start of the robot's callback, compared with the signed pipeline.

| Scenario, default settings | Signed pipeline p50 | Channel p50 | p50 speed-up [95% CI] | p99 speed-up [95% CI] | 50× goal |
|---|---|---|---|---|---|
| Same host, fixed rate | 2.4–2.8 ms | 32–40 µs | 72× [62, 83] | 40× [24, 67] | p50 PROVEN, p99 NOT PROVEN |
| Same host, irregular intervals | 2.5–3.0 ms | 178–227 µs | 14× [12, 16] | 11× [10, 13] | Not reached |
| Across hosts, both layers on | 1.1–1.4 ms | 64–71 µs | 18× [16, 20] | 12× [10, 15] | Not reached |

PROVEN means that the lower end of the 95% interval is at least 50×. NOT PROVEN means that the interval includes 50×.

**Conditions**

- Cloud virtual machines only, x86_64, 4 vCPUs. **Not run on ARM, on robots or over a physical network.**
- C++ nodes, `Twist` at 100 Hz, 5 alternating rounds of 10,000 commands per version (3,000 for irregular intervals). No command was lost.
- "Across hosts" is two network namespaces on one machine, so it contains no physical network latency. The signed pipeline
  ran through a wireguard-go tunnel there, the channel through IPsec.
- The same-host and across-host rows come from different machines. Do not compare them with each other.
- The wake-up of the commander's own timer is not included. Counted from a command's scheduled time, the speed-up is much smaller.
- Measured version: `5c3482b`. The Python bindings were changed afterwards (Ctrl-C and timeouts) and **not measured again**.
  The C++ code that runs per command is unchanged.

All scenarios, raw data and the independent recomputation: [report (Traditional Chinese)](review/fast-secure/REPORT.md).

### Historical Signed Pipeline Benchmark (100 commands)

> **Historical data.** Do not compare this table with the one above: the definition, the load and the machine differ.

The benchmark compares a plain ROS 2 command path with the application-layer
signed command pipeline. Latency is measured as end-to-end command delivery time.

| Mode | Samples | p50 e2e | p95 e2e | p99 e2e | Max | Success Rate |
|------|--------:|--------:|--------:|--------:|----:|-------------:|
| plain | 100 | 0.745 ms | 1.119 ms | 1.231 ms | 1.262 ms | 100% |
| app_sig | 99 | 3.269 ms | 7.456 ms | 116.083 ms | 162.747 ms | 99% |

> These historical numbers have three limits. app_sig sent 100 commands and received 99, so its success rate is 99%. Its latency
> starts after signing, so it excludes signing and everything before it and is not the same quantity as plain. The run did not
> wait for the nodes to connect. The code has since been fixed; these numbers have not been regenerated.

The `app_sig` path adds the expected signing and verification overhead while
keeping the main latency distribution low. Most `app_sig` samples complete
within single-digit milliseconds, while a small number of outliers introduce a
long-tail latency distribution. The p99 value is therefore affected by tail
latency and should not be interpreted as "always under 10 ms."

#### Latency Distribution (Main Range)

![latency](docs/fig_latency_box_zoom.png)

#### End-to-End Latency CDF

![cdf](docs/fig_latency_cdf.png)

<details>
<summary>Full Range Latency (including outliers)</summary>

![full](docs/fig_latency_box_full.png)

</details>

## Reproduce Benchmark

These commands rerun the signed pipeline benchmark. For the low-latency channel see
[section 9 of its report](review/fast-secure/REPORT.md#9-重現).

Full benchmark run:

```bash
source /opt/ros/humble/setup.bash
source install/setup.bash

python3 scripts/run_and_plot_benchmark.py \
  --count 100 \
  --rate-hz 20 \
  --keys-dir ./src/keys \
  --output-dir docs
```

Plot-only mode uses existing CSV files and regenerates plots without re-running
ROS 2 benchmark launch files:

```bash
python3 scripts/run_and_plot_benchmark.py \
  --plot-only \
  --plain-csv docs/benchmark_plain.csv \
  --app-sig-csv docs/benchmark_app_sig.csv \
  --output-dir docs
```

## Historical Benchmark Environment

- ROS 2 Humble
- Local single-machine benchmark
- Count: 100
- Publish rate: 20 Hz
- Metric: end-to-end command delivery latency
- Mode comparison: plain vs app_sig

## Known Limitations

Low-latency channel:

- Only topics configured in `channels` are protected. Other topics, services and actions are not.
- Keys, topics and IPsec must be set up by hand. Installing the package does not enable them.
- Sourcing the workspace sets `ROS_LOCALHOST_ONLY=1`, so tools such as RViz on other hosts see no topics. To allow plain topics on the
  network, set `ROS2_PQC_LOCAL_TOPICS=0` before sourcing, or `ROS_LOCALHOST_ONLY=0` afterwards. A 0 set before sourcing has no effect,
  because the setup files of ROS set the same value. Versions before 2026-12-25 did not set it, although their documentation said so.
- An attacker who shares the commander's IP address and can receive replies can block new connections. Existing ones are not affected.
- If the receiver is killed or loses power, the last seconds of signature evidence are lost.
- No external cryptographic review. Not run: ARM, robots, a physical network, start-up through systemd, latency of the gateway mode.

Signed pipeline:

- It focuses on application-layer command integrity and authenticity.
- It has no payload encryption, dynamic key exchange or automatic key rotation.
- Only the signer-to-verifier hop is protected. `/cmd_vel/raw`, `/cmd_vel/verified` and flooding need [SROS2](docs/sros2_en.md).
- Signer and verifier clocks must agree within 100 ms, commander and signer clocks within `ttl_ms`. See [recovery from clock errors](docs/threat_model_en.md).
- Robots that share a DDS domain each need their own `robot_id`, or commands run more than once. See [one signer, several robots](docs/threat_model_en.md#one-signer-several-robots).
- `sign_ns` is recorded as 0 unless `ROS2_PQC_TIMING_DIR` is set.
- The historical benchmark above is from a local single-machine run.

## Future Work

- Add a key rotation workflow to the signed pipeline. The low-latency channel already has one.
- Send one command to a whole group of robots over the low-latency channel.
- Reduce the latency of irregular commands without keeping a CPU core busy.
- Integrate with Nav2 or TurtleBot3 command pipelines.

## Documentation

- [Tutorial](docs/tutorial_en.md) / [繁體中文教學](docs/tutorial_zh.md)
- [架構說明](docs/architecture_zh.md) / [Architecture](docs/architecture_en.md)
- [威脅模型](docs/threat_model_zh.md) / [Threat model](docs/threat_model_en.md)
- [低延遲通道 / Low-latency channel (Traditional Chinese)](docs/fast_channel_zh.md): [architecture](docs/architecture_fast_zh.md), [measurements](review/fast-secure/REPORT.md)
- [SROS2 latency comparison (Traditional Chinese)](review/phase3-latency/SROS2-REPORT.md)
- [SROS2 設定](docs/sros2_zh.md) / [SROS2 setup](docs/sros2_en.md)
- [訊息格式](docs/message_spec_zh.md) / [Message spec](docs/message_spec_en.md)
- [Benchmark 說明](docs/benchmark_plan_zh.md) / [Benchmark plan](docs/benchmark_plan_en.md)
- [安全審查與修復總覽 (security review, Traditional Chinese)](review/README.md)
