#!/usr/bin/env bash
# 時鐘狀態檔的真實行程測試。在容器內執行：state_e2e.sh <keys_dir>
K=$1; V=/ros2_ws/install/ros2_pqc_verifier/lib/ros2_pqc_verifier/verifier_node
run() { exec "$V" --ros-args -p trust_store_path:=$K/trust/trust_store.yaml "${@}" 2>&1; }
export -f run; export V K
fil() { grep -oE '\[(WARN|ERROR)\].*' | cut -d: -f2- | cut -c1-230 | sort | uniq -c; }
echo "-- 預設路徑與權限"
for u in 0022 0002 0000; do H=$(mktemp -d); (umask $u; HOME=$H timeout -s INT 3 bash -c run >/dev/null); echo "umask $u: $(cd $H; stat -c '%a %n' .ros/ros2_pqc .ros/ros2_pqc/*| tr '\n' ' ')"; done
echo "-- 不同設定的檔名"
export HOME=$(mktemp -d)
timeout -s INT 3 bash -c 'run -r __ns:=/r1' >/dev/null & timeout -s INT 3 bash -c 'run -p robot_id:=r2' >/dev/null &
ROS_DOMAIN_ID=7 timeout -s INT 3 bash -c run >/dev/null & timeout -s INT 3 bash -c 'run -r /cmd_vel/verified:=/a/out' >/dev/null &
timeout -s INT 3 bash -c 'run -r /cmd_vel/verified:=/b/out' >/dev/null & wait; ls $HOME/.ros/ros2_pqc
echo "-- 無法寫入"
H=$(mktemp -d); export ROS_LOG_DIR=/tmp/lg; echo x > $H/.ros; echo "~/.ros 是檔案:"; HOME=$H timeout -s INT 4 bash -c run | fil
mkdir -p /tmp/rootown/.ros/ros2_pqc; chmod 755 /tmp/rootown /tmp/rootown/.ros /tmp/rootown/.ros/ros2_pqc; chmod -R a+rX $K
echo "目錄屬於 root，以一般使用者執行:"; setpriv --reuid 1234 --regid 1234 --clear-groups env HOME=/tmp/rootown ROS_LOG_DIR=/tmp/lg1234 timeout -s INT 4 bash -c run | fil
echo "400 位數的檔案:"; H=$(mktemp -d); mkdir -p $H/.ros/ros2_pqc; python3 -c "print('9'*400,end='')" > $H/.ros/ros2_pqc/clock_state.0.cmd_vel.verified; HOME=$H timeout -s INT 4 bash -c run | tail -1
echo "-- SIGKILL 60 次，每次在 1.46 至 2.3 s 之間（每次啟動後的第一次寫檔附近）"
export HOME=$(mktemp -d); F=$HOME/.ros/ros2_pqc/clock_state.0.cmd_vel.verified
for w in 1 2 3 4; do (export HOME=$HOME/$w; mkdir $HOME; F=$HOME/.ros/ros2_pqc/clock_state.0.cmd_vel.verified; p=0; bad=0; n=0
 for i in $(seq 15); do timeout -s KILL $(python3 -c "print(1.4+$i*.06)") "$V" --ros-args -p trust_store_path:=$K/trust/trust_store.yaml >/dev/null 2>&1; [ -e $F ] || continue; c=$(cat $F); n=$((n+1)); [[ $c =~ ^[0-9]{19}$ ]] && [ $c -ge $p ] || bad=$((bad+1)); p=${c:-0}; done 2>/dev/null; echo "可讀 $n 次，異常或變小 $bad") & done; wait
