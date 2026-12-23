#!/usr/bin/env bash
# 在容器內重複執行「未修改」的產品 benchmark。用法：run_product_bench.sh <輸出目錄> <重複次數>
# 100 筆 / 20 Hz 約 5 s；14 s 仍未結束即記為沒有自行結束（exit=124）。
OUT=$1; mkdir -p "$OUT"
for i in $(seq -w "$2"); do
  for m in plain app_sig; do
    export ROS_DOMAIN_ID=$((10 + 10#$i))
    timeout -s INT 14 ros2 launch ros2_pqc_bringup bench_$m.launch.py count:=100 rate_hz:=20.0 \
      output_csv:="$OUT/$m.$i.csv" >"$OUT/$m.$i.log" 2>&1
    echo "$m $i exit=$? rows=$(($(wc -l <"$OUT/$m.$i.csv") - 1))" | tee -a "$OUT/exits.txt"
  done
done
