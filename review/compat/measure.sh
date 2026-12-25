#!/usr/bin/env bash
# 在量測容器內執行 runs.json 的一項：measure.sh NAME OUTPUT
set -eo pipefail
export ROS_SECURITY_ENABLE=false PYTHONWARNINGS=ignore  # 各情況的保護由腳本自行設定
. /opt/ros/humble/setup.sh; . /ros2_ws/install/setup.sh
export OUT="$2"; mkdir -p "$OUT"
python3 -c 'import json,sys; [print(x) for x in json.load(open(sys.argv[1]))[sys.argv[2]]]' /compat/runs.json "$1" | {
  n=0
  while IFS= read -r line; do
    n=$((n + 1))
    eval "set -- $line"  # 內容是 repo 內的固定參數，可含引號
    script=$1; shift
    [ "$script" = big.py ] && set -- "$@" --bench /bench/big_bench
    python3 "/compat/$script" "$OUT/$n" "$@" </dev/null
  done
}
