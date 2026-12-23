#!/usr/bin/env bash
# 容器內執行；/src 是查核對象 ed416eb 的內容，/audit 是本目錄。
mkdir -p /ros2_ws/src && cp -r /src/src/. /ros2_ws/src/ && cd /ros2_ws && source /opt/ros/humble/setup.bash
colcon build --symlink-install >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
source install/setup.bash
gcc -shared -fPIC -O2 -o /tmp/shim.so /tmp/shim.c -ldl || exit 1
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONWARNINGS=ignore
D=20; cd /src/review/phase2-fuzz
job() { D=$((D+1)); ( ROS_DOMAIN_ID=$D "$@" >/tmp/j$D 2>&1; echo "rc=$?" >>/tmp/j$D ) & while [ "$(jobs -rp | wc -l)" -ge 4 ]; do sleep .2; done; }
strict() { # 關閉 xfail 重跑，每輪換 seed，只留下失敗位置與訊息
  for s in $(seq "$1" "$2"); do
    for f in test_verifier_props.py test_live_props.py; do python3 -m pytest -q -p no:cacheprovider --runxfail --tb=short --hypothesis-seed="$s" $f -k strict 2>&1; done \
      | grep -E '^(test_|live|harness)\S*\.py:[0-9]+: in|^E   (Assert|assert|\w+Error)|^E       (k|ahead)=| failed| error' | grep -vE ':(89|100): in' | sed -E 's/in [0-9.]+s.*//; s/VerificationEvent\(.*/…/'
  done | sort | uniq -c; }
export -f strict
job python3 /audit/probe.py logic
job python3 /audit/probe.py live
job python3 /audit/variants.py 未改動的副本 修正A：拒絕' nanosec >= 1e9' 
job python3 /audit/variants.py 修正B：拒絕未來時間戳 修正C：無法解碼時發出事件
job python3 /audit/variants.py 修正D：wire' 字串內含 NUL 就拒絕'
job python3 /audit/variants.py 掩蓋1：修正A，但多發一筆事件
job python3 /audit/variants.py 掩蓋2：收到無法解碼的封包就結束行程
job python3 /audit/variants.py 掩蓋3：節點就緒但完全不處理訊息
for r in 1 2 3; do job python3 /audit/stale.py; done
job bash -c 'strict 1 10'
job bash -c 'strict 11 20'
job python3 /audit/teardown.py a
job python3 /audit/teardown.py b
job python3 /audit/teardown.py c
wait
for i in $(seq 21 $D); do echo "---- 工作 $i"; grep -vE 'faulthandler|^sequence size exceeds' /tmp/j$i; done
