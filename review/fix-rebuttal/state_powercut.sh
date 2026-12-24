#!/usr/bin/env bash
# 斷電模擬（主機端以 root 執行）：真實 verifier 寫入 loop 裝置上的檔案系統，以 xfs_io shutdown（不寫回日誌）切斷，
# 重新掛載後檢查狀態檔。斷電時刻以遞增的偏移分散在一個存檔週期內。用法：state_powercut.sh <版本> <次數> [檔案系統...]
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; V=$1 N=$2; shift 2
one() {
  fs=$1 i=$2; D=$(mktemp -d); truncate -s 400M $D/img; mkfs.$fs -q $D/img >/dev/null 2>&1; mkdir $D/m; mount -o loop $D/img $D/m || { echo "$fs 無法掛載"; return; }
  c=$(docker run -d --rm --network none -v $D/m:/h -e ROS_HOME=/h "pqc-t:$V" bash -c '. /opt/ros/humble/setup.bash; . /ros2_ws/install/setup.bash; exec /ros2_ws/install/ros2_pqc_verifier/lib/ros2_pqc_verifier/verifier_node')
  sleep $(python3 -c "print(${START:-5} + $i * .13)")
  if [ $fs = btrfs ]; then                                  # 不支援 shutdown：改為複製掛載中的映像，複製不是單一時刻，較弱
    t=$(date +%s%N); cp --sparse=always $D/img $D/img2; e="(複製映像 $(( ($(date +%s%N)-t)/1000000 )) ms)"
  else xfs_io -x -c shutdown $D/m >/dev/null 2>$D/err; t=$(date +%s%N); e=$(cat $D/err); fi
  docker kill $c >/dev/null 2>&1; for k in 1 2 3 4 5 6; do umount $D/m 2>/dev/null && break; sleep .5; done
  [ $fs = btrfs ] && mv $D/img2 $D/img
  mount -o loop $D/img $D/m && s=$(cat $D/m/ros2_pqc/clock_state.0.cmd_vel.verified 2>/dev/null)
  if [[ "$s" =~ ^[0-9]{19}$ ]]; then echo "$fs 落後 $(python3 -c "print(round(($t-$s)/1e9,2))") s $e"; else echo "$fs 檔案遺失或損毀 '$s' $e"; fi
  umount $D/m
}
for fs in ${@:-ext4 xfs}; do for i in $(seq $N); do one $fs $i & [ $((i % 4)) = 0 ] && wait; done; wait; done
