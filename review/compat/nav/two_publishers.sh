#!/usr/bin/env bash
# 對照：plain、SROS2、逐筆簽章通道，各在 1、2 個同時送出與 6 個（1 個送出、5 個閒置）發布者時的送達率。
# 需要已建置的工作區。用法：two_publishers.sh OUTPUT
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"; OUT="$1"; mkdir -p "$OUT"
export PYTHONUNBUFFERED=1 PYTHONWARNINGS=ignore
[ -d "$OUT/sros2" ] || pqc_fleet --dir "$OUT/sros2" secure --name robot_1 --domain 21 >/dev/null
[ -d "$OUT/command" ] || pqc_fleet --dir "$OUT/command" secure --name robot_1 --domain 22 --command /cmd_vel >/dev/null
for case in "1 1" "2 2" "6 1" "6 2"; do
  for mode in plain sros2 command; do
    (
      if [ $mode = plain ]; then export ROS_SECURITY_ENABLE=false ROS_DOMAIN_ID=20 RMW_IMPLEMENTATION=rmw_fastrtps_cpp; else . "$OUT/$mode/current/env"; fi
      python3 "$HERE/two_publishers.py" recv 19 >"$OUT/recv" 2>"$OUT/$mode-${case/ /-}.recv.log" &
      sleep 1
      python3 "$HERE/two_publishers.py" send $case 10 >"$OUT/send" 2>"$OUT/$mode-${case/ /-}.send.log"
      wait
      echo "$mode | $(cat "$OUT/send") | $(cat "$OUT/recv") | sessions: $(grep -c established "$OUT/$mode-${case/ /-}.recv.log")"
    )
  done
done
