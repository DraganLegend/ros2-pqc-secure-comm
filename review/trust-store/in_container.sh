#!/usr/bin/env bash
# 在容器內執行：建置後平行跑元件層與節點層。repo 唯讀掛在 /src。
mkdir -p /ros2_ws/src /tmp/out /tmp/oldoqs && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws || exit 1
source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/out/build.log 2>&1 || { cat /tmp/out/build.log; exit 1; }
source install/setup.bash
export PYTHONPATH="/src/review/trust-store:$PYTHONPATH" PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore

# 舊 wrapper：專案最後一個 commit (2026-05-02) 當時 liboqs-python 的預設分支內容。
OLD=$(git -C /opt/liboqs-python rev-list -1 --before='2026-05-02T22:47:32+08:00' HEAD)
git -C /opt/liboqs-python archive "$OLD" oqs | tar -x -C /tmp/oldoqs
echo "old wrapper commit: $(git -C /opt/liboqs-python log -1 --format='%H %cI' "$OLD")"

cd /tmp
names=(); pids=(); id=50
launch() { # name, command...
  local n=$1; shift; id=$((id+1))
  ROS_DOMAIN_ID=$id timeout 90 "$@" >"/tmp/out/$n.txt" 2>&1 & names+=("$n"); pids+=($!)
  while [ "$(jobs -rp | wc -l)" -ge 4 ]; do sleep 0.2; done
}
T=/src/review/trust-store
launch store python3 $T/repro_store.py
launch store_old_wrapper env OLD_WRAPPER=1 PYTHONPATH="/tmp/oldoqs:$PYTHONPATH" python3 $T/repro_store.py
for s in controls quoted_false revoke swap empty_pub oracle two_verifiers cwd perm_and_param bad_store; do
  launch "node_$s" python3 $T/repro_nodes.py $s
done
launch node_empty_pub_old_wrapper env OLD_WRAPPER=1 PYTHONPATH="/tmp/oldoqs:$PYTHONPATH" python3 $T/repro_nodes.py empty_pub
rc=0
for i in "${!pids[@]}"; do
  wait "${pids[$i]}"; r=$?; [ $r -eq 0 ] || rc=1
  echo; echo "===== ${names[$i]} (exit=$r) ====="; cat "/tmp/out/${names[$i]}.txt"
done
echo; [ $rc -eq 0 ] && echo 'ALL OBSERVATIONS MATCH THE REPORT' || echo 'SOME OBSERVATIONS DIFFER FROM THE REPORT'
exit $rc
