#!/usr/bin/env bash
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws || exit 1
source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/build.log 2>&1 || { tail -30 /tmp/build.log; exit 1; }
source install/setup.bash
ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite >/dev/null 2>&1
export PYTHONPATH="/src/review/canonical-rebuttal:$PYTHONPATH" PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore

# 平行跑各案例，各自獨立 ROS_DOMAIN_ID
names=(); pids=(); id=60
go(){ local n=$1; id=$((id+1)); ROS_DOMAIN_ID=$id timeout 90 python3 /src/review/canonical-rebuttal/tests.py "$n" >"/tmp/$n.out" 2>&1 & names+=("$n"); pids+=($!); }
go unique; go nomut; go cb03; go cb02_downstream; go cb01; go misc
# 確認性重跑對方關鍵腳本（t4 綁定/NaN、t5 突變）
git -C /src archive origin/claude/project-thread-h9snv0 review/canonical | tar -x -C /tmp
export PYTHONPATH="/tmp/review/canonical:$PYTHONPATH"
id=$((id+1)); ROS_DOMAIN_ID=$id timeout 90 python3 /tmp/review/canonical/t4_binding.py >/tmp/their_t4.out 2>&1 & names+=("their_t4"); pids+=($!)
id=$((id+1)); ROS_DOMAIN_ID=$id timeout 90 python3 /tmp/review/canonical/t5_mutation.py >/tmp/their_t5.out 2>&1 & names+=("their_t5"); pids+=($!)
id=$((id+1)); ROS_DOMAIN_ID=$id timeout 90 python3 /tmp/review/canonical/t2_verifier.py >/tmp/their_t2.out 2>&1 & names+=("their_t2"); pids+=($!)
rc=0
for i in "${!pids[@]}"; do wait "${pids[$i]}" || rc=1; echo; echo "===== ${names[$i]} ====="; cat "/tmp/${names[$i]}.out"; done
exit $rc
