# SROS2 Setup

The application-layer signature protects only the signer-to-verifier hop. These three rules need DDS access control:

- only the commander may publish `/cmd_vel/raw`
- only the verifier may publish `/cmd_vel/verified`
- only the signer may publish `/cmd_vel/signed`, so nodes without credentials cannot flood it

Permissions are in `src/ros2_pqc_bringup/security/policy.xml`: one enclave per node, and no enclave may call parameter services.

## Create the Keystore

Set the `ROS_DOMAIN_ID` of the deployment first. It is written into the permission and governance files of the keystore. On another
domain, nodes fail to start with `Not found topic access rule for topic ros_discovery_info`; create a new keystore for that domain.

```bash
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=0                      # the value used at run time
export KEYSTORE=$HOME/ros2_pqc_keystore      # outside the repository
POLICY=$(ros2 pkg prefix ros2_pqc_bringup)/share/ros2_pqc_bringup/security/policy.xml

ros2 security create_keystore "$KEYSTORE"
for name in commander signer verifier consumer; do
  ros2 security create_enclave "$KEYSTORE" /ros2_pqc/$name
  ros2 security create_permission "$KEYSTORE" /ros2_pqc/$name "$POLICY"
done
```

The keystore holds private keys; do not commit it. On each host deploy only the enclaves of its own nodes, and never put the
`private/` directory (the CA key) on a robot.

## Run

```bash
export ROS_SECURITY_KEYSTORE=$KEYSTORE
export ROS_SECURITY_ENABLE=true
export ROS_SECURITY_STRATEGY=Enforce
export ROS_LOCALHOST_ONLY=0                  # only if the nodes run on several hosts; sourcing the workspace sets 1
ros2 launch ros2_pqc_bringup app_sig.launch.py keys_dir:=/ros2_ws/src/keys
```

`app_sig.launch.py` already assigns the enclaves. `ROS_SECURITY_STRATEGY` must be `Enforce`: with `Permissive`, a node without
credentials still starts, unprotected.

## Use Your Own Nodes

- Run the command source as `/ros2_pqc/commander` and the motor side as `/ros2_pqc/consumer`. Node names must match the policy,
  or edit the policy.
- For nodes in a namespace, change both `ns` and the topic names in the policy.
- Create a new enclave for each new node; do not share one.
- With several robots, give each verifier its own enclave that may publish only its own output: copy the policy, change the
  enclave path to, for example, `/robot1/verifier`, and change `cmd_vel/verified` and `pqc/verify_event` to
  `robot1/cmd_vel/verified` and `robot1/pqc/verify_event`. Start it with `robot_id:=robot1` and `--enclave /robot1/verifier`.
  Change the consumer on the motor side in the same way.

## Limits

- A node with commander credentials can send any command, and the signer signs it.
- A compromised host with signer credentials can still flood `/cmd_vel/signed`.
- Network-level denial of service, such as saturating the link, needs network isolation.
- It adds latency: about 0.45 ms at p50 and 0.60 ms at p99 end to end, on a single cloud host at 100 Hz. More of the commands sent
  before discovery completes are lost at startup, too. Not measured across hosts or on arm64. See the
  [report (Traditional Chinese)](../review/phase3-latency/SROS2-REPORT.md).
- SROS2 credentials use classical elliptic-curve signatures, not a post-quantum algorithm.
- `bench_*.launch.py` assigns no enclaves and does not run as is with security enabled.

Attack tests: `tests/fixes/run.sh -k p1_`.
