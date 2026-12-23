#!/usr/bin/env bash
# 確定性重現 LAT-03 與 LAT-04：未修改的 latency_runner 先啟動 1.5 s，signer/verifier 才啟動。
# 在容器內執行，需先 source prepare.sh。
export ROS_DOMAIN_ID=99 PYTHONWARNINGS=ignore; K=/ros2_ws/src/keys; T=$(mktemp -d)
timeout -s INT 15 ros2 topic echo --once /cmd_vel/signed ros2_pqc_interfaces/msg/SignedTwist >"$T/signed.txt" 2>/dev/null & E=$!
sleep 1
timeout -s INT 14 ros2 run ros2_pqc_bench latency_runner --ros-args -p mode:=app_sig -p count:=100 -p rate_hz:=20.0 -p output_csv:=$T/out.csv >"$T/r.log" 2>&1 & R=$!
sleep 1.5
timeout -s INT 14 ros2 run ros2_pqc_signer signer_node --ros-args -p private_key_path:=$K/signer/mldsa44_private.key >/dev/null 2>&1 &
timeout -s INT 14 ros2 run ros2_pqc_verifier verifier_node --ros-args -p trust_store_path:=$K/trust/trust_store.yaml >/dev/null 2>&1 &
wait $R; echo "latency_runner exit=$?（124 = 14 s 逾時；100 筆 / 20 Hz 應約 5 s 結束）"; wait $E
echo "CSV 筆數=$(($(wc -l <"$T/out.csv") - 1))/100"; echo '首兩列：'; sed -n 2,3p "$T/out.csv"; echo '末列：'; tail -1 "$T/out.csv"
echo '收到的一則 SignedTwist：sequence 與 runner 寫入 linear.x 的編號'; grep -A1 '^  linear:' "$T/signed.txt"; grep '^sequence' "$T/signed.txt"
wait
