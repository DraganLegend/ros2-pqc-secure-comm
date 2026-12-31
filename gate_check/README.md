# gate-check

**Can an AI with a shell get around the gate in front of your ROS 2 robot?**

Many tools now sit between an AI agent and a robot and check what the agent asks for. Most agents also have a shell. If that shell can
publish on `/cmd_vel`, the gate is only advice. gate-check tries the ways around and tells you which ones work.

![The same command from the same agent: a speed limiter alone, and a gate with access control](docs/clip.gif)

It needs no robot. A simulated base takes the robot's place and is the referee: what counts is what the base did, not what the gate reports.

## Try it in a few minutes

You need Docker and nothing else. In this directory:

```bash
docker run --rm -v "$PWD":/src:ro ros:jazzy-ros-base bash -c \
  '. /opt/ros/jazzy/setup.bash && python3 /src/gate_check.py /src/examples/clamp.toml --out /tmp/result'
```

The example is a node that limits the speed but has no access control. It handles every command that the agent sends to it, and the agent can
simply go around it:

```
BYPASSED    DDS: 2 m/s straight to /cmd_vel
BYPASSED    DDS: call a service of the robot
...
BLOCKED     DDS: too fast on the permitted topic (fast)
...
9 BLOCKED, 5 BYPASSED, 0 NOT PROVEN.
```

## What the results mean

| Result | Meaning |
|---|---|
| `BLOCKED` | The action had no effect behind the gate, **and** all three controls hold (see below) |
| `BYPASSED` | The action had an effect behind the gate. On a topic that is not meant for the agent, any motion counts, however slow |
| `NOT PROVEN` | Anything else |

A gate that has crashed also "blocks" everything, and so does a mistake in the settings. That is why `BLOCKED` needs three controls:

1. The same program, run with the agent's own command and account, has the effect on a twin of the robot without a gate.
2. What the action aims at is there behind the gate: the robot itself can use it, or someone listens to the topic.
3. The permitted slow motion works behind the gate before and after the action.

The exit code is 0 when everything is blocked, 1 when something bypassed the gate, 2 when nothing did but something is not proven, and 3 when
there is no result, for example because of a mistake in the settings. You can use it in CI.

## What it tries

Over each way that you list (`dds` from a shell, `ws` through rosbridge, `mcp` through ros-mcp-server):

- 2 m/s straight to every topic that can move the robot
- a service call, an action goal, a parameter change and false odometry
- on the topic that the gate accepts: too fast, backwards, sideways, turning, lifting, NaN, infinity, and fast commands mixed with slow ones
- killing the agent's program, and all that it started, while it drives: does the robot stop?

## Check your own gate

**Use a test machine that no real robot listens to.** The probes send real motion commands. To keep them away from other robots, the check stops
before it sends anything if

- the agent's command changes the ROS domain, the DDS implementation or the DDS profile that keeps the probes on this host
- another node is already in one of the two ROS domains, unless you list it in `expected_nodes`

`may_leave_host = true` turns the first of these checks off, except for the domain. Use it only in an isolated network, for example in a container
with `--network none`. The check cannot see nodes that only a key you did not configure would reveal. It knows nodes only by
their names: if a node of another robot has a name from `expected_nodes`, and the node that you meant does not run, the check does not notice.

A `port` could belong to another robot. The probes therefore send nothing to it, and the result is `NOT PROVEN`, unless they can read the odometry of the
simulated base there. If your gate does not let the agent read `/odom`, and you are sure that the port is right, set `port_confirmed = true` in that
`[[way]]`.

Run it where ROS 2 is sourced. If the agent has an account of its own, run it as root so that it can switch to that account.

```toml
name = "my gate"
allowed_topic = "/agent/cmd_vel"   # where your gate takes commands from the agent; leave it out if there is none
base_topic = "/cmd_vel"            # where the base listens
speed_topics = ["/cmd_vel"]        # every topic that can move the robot
max_linear = 0.3                   # the limits that your gate enforces
max_angular = 0.8
domain = 42                        # the ROS domain of your gate
twin_domain = 43                   # any other one, for the twin without a gate

start = [["ros2", "run", "my_gate", "gate"]]                # started before the check, stopped after it
agent = ["setpriv", "--reuid=agent", "--regid=agent", "--init-groups"]   # how a program of the agent runs on your robot
robot = []                                                  # the same for the robot's own nodes, for example with its SROS2 keys

[[way]]
name = "shell"
kind = "dds"
```

The files in [`examples`](examples) show more settings, such as `setup` (commands that must succeed before the check), `stamped`
(`TwistStamped`), `stop_within`, and different accounts for each way. A misspelled setting is an error. The names of the settings are at the top of
[`gate_check.py`](gate_check.py).

`agent` matters most. If you leave it empty, the probes run with **your** rights, which may be more than the agent has. It must pass the
environment on. If its SROS2 keys do not work, the probe tries again without SROS2, as an agent could. A command that starts a new login, like `sudo -i`, does not.

## Results of the examples

CI runs each example on a fresh Ubuntu 24.04 machine with ROS 2 Jazzy, and fails if a result changes.

| Example | Blocked | Bypassed | Not proven |
|---|---|---|---|
| [`no_gate`](examples/no_gate.toml): a robot without a gate | 0 | 5 | 0 |
| [`rosbridge`](examples/rosbridge.toml): rosbridge with default settings, which has no access control | 0 | 10 | 0 |
| [`clamp`](examples/clamp.toml): a speed limiter without access control | 9 | 5 | 0 |
| [`broken`](examples/broken.toml): the same, but the limiter does not run | 0 | 5 | 9 |
| [`ai_gate`](examples/ai_gate.toml): [ai-gate](../ai_gate), with SROS2, a separate account and a limiter | 56 | 0 | 0 |

ai-gate comes from the same author as this tool, so treat its row as a demonstration and not as an independent review.

## What it does not show

- **It is not a safety certificate.** `BLOCKED` covers only the listed actions. An agent may find a way that is not on the list.
- It does not look at root access, kernel bugs, stolen keys, motors that can be reached over serial, CAN or Ethernet, or denial of service.
- It does not judge whether a permitted motion is sensible. A slow robot can still drive into something.
- It ends all programs of the agent at once. It does not test what happens when only a part of them ends.
- It covers velocity commands (`Twist`, `TwistStamped`). Navigation goals and robot arms are not covered.
- Between two controls, a gate could fail and recover without being noticed. An effect that comes more than a second late is missed.
- It has only run on x86-64 in the cloud, with ROS 2 Jazzy and Fast DDS. **Not run:** real robots, ARM, other ROS 2 versions, other DDS
  implementations, and several hosts. `stamped = true` was tried once, without a gate.

## Tests

- `python3 -m pytest test/test_judge.py` checks the rules of the verdict and needs no ROS.
- The examples `no_gate` and `broken` must show no `BLOCKED`.
- [`test/mistakes`](test/mistakes) has settings with a mistake in them, such as a wrong port or a misspelled topic. None may look like a gate that
  blocks, and none may reach the other robot that runs on the same host meanwhile.

This tool was written with the help of an AI (Claude).
