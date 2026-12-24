#!/usr/bin/env bash
# 三台「主機」（network namespace：station、robot、outsider）接在同一個橋接器上，用 pqc_fleet 設定後檢查線路。
# 需要 root、/dev/net/tun、tcpdump、wireguard-tools、wireguard-go，並先 source 工作區。用法：hosts.sh <輸出目錄>
set -uo pipefail
OUT="${1:?output directory}"; mkdir -p "$OUT"; umask 077
W="$(mktemp -d)"; export PYTHONUNBUFFERED=1 PYTHONWARNINGS=ignore
FAILED=0
result() { if [ "$2" = 0 ]; then echo "PASS  $1"; else echo "FAIL  $1"; FAILED=1; fi; }
unset "${!ROS_SECURITY@}" "${!ROS2_PQC@}" FASTRTPS_DEFAULT_PROFILES_FILE RMW_IMPLEMENTATION
export ROS_LOCALHOST_ONLY=0  # 工作區預設為 1，外人與對照組會因此碰不到網路
ip link add pqcbr type bridge && ip link set pqcbr up
n=1
for h in station robot outsider; do
  ip netns add $h; ip link add "l-$h" type veth peer name eth0 netns $h; ip link set "l-$h" master pqcbr up
  ip -n $h addr add 192.0.2.$n/24 dev eth0; ip -n $h link set eth0 up; ip -n $h link set lo up
  ip -n $h route add default dev eth0; n=$((n + 1))
done
for h in station robot; do
  wg genkey >"$W/$h.key"; wg pubkey <"$W/$h.key" >"$W/$h.pub"
  ip netns exec $h wireguard-go wg-$h >"$W/$h.wg" 2>&1
done
ip -n station addr add 10.99.0.1/24 dev wg-station; ip -n robot addr add 10.99.0.2/24 dev wg-robot
ip netns exec station wg set wg-station private-key "$W/station.key" listen-port 51820 peer "$(cat "$W/robot.pub")" allowed-ips 10.99.0.2/32 endpoint 192.0.2.2:51820
ip netns exec robot wg set wg-robot private-key "$W/robot.key" listen-port 51820 peer "$(cat "$W/station.pub")" allowed-ips 10.99.0.1/32 endpoint 192.0.2.1:51820
ip -n station link set wg-station up; ip -n robot link set wg-robot up
ip netns exec robot ping -qc 3 -i 0.3 10.99.0.1 >/dev/null; result "VPN（wireguard-go feature-mlkem）連通" $?

python3 - "$W/node.py" <<'P'
import re, sys
source = open('/repo/src/ros2_pqc_tool/test/test_fleet.py').read()
open(sys.argv[1], 'w').write(re.search(r"NODE = '''(.*?)'''", source, re.S).group(1))
P
on() { local h=$1; shift; ip netns exec "$h" env ROS2_PQC_DIR="$W/$h" ROS_DOMAIN_ID=7 bash -c '[ -r "$ROS2_PQC_DIR/current/env" ] && [ -z "${PLAIN:-}" ] && . "$ROS2_PQC_DIR/current/env"; exec "$@"' - "$@"; }
capture() { timeout "$2" tcpdump -i pqcbr -w "$OUT/$1.pcap" 'ip or ip6' 2>/dev/null & sleep 1; }
packets() { tcpdump -nr "$OUT/$1.pcap" "$2" 2>/dev/null | wc -l; }
words() { strings "$OUT/$1.pcap" | grep -cE 'hello|/chat|cmd_vel|rt/|robot_1|geometry_msgs'; }
scene() { # name
  capture "$1" 24
  on robot timeout 22 python3 "$W/node.py" robot >"$OUT/$1.robot" 2>&1 &
  sleep 2
  on station timeout 19 python3 "$W/node.py" station >"$OUT/$1.station" 2>&1 &
  PLAIN=1 on outsider env ROS_DOMAIN_ID=7 RMW_IMPLEMENTATION=rmw_fastrtps_cpp timeout 18 python3 "$W/node.py" station 9.0 >"$OUT/$1.outsider" 2>&1 &
  (sleep 8; PLAIN=1 on outsider env ROS_DOMAIN_ID=7 RMW_IMPLEMENTATION=rmw_fastrtps_cpp timeout 9 python3 "$W/node.py" seen >"$OUT/$1.seen" 2>&1) &
  wait $(jobs -p)
}
complete() { grep -q 'cmd 0.25' "$OUT/$1.robot" && grep -q 'chat hello' "$OUT/$1.robot" && grep -q 'answer from robot' "$OUT/$1.station" && grep -q 'accepted True' "$OUT/$1.station"; }

echo '--- 對照：沒有保護'
PLAIN=1 scene plain
grep -q 'cmd 9.0' "$OUT/plain.robot"; result '對照：外人能移動機器人' $?
[ "$(words plain)" -gt 0 ]; result "對照：線路上有明文（$(words plain) 行）" $?

echo '--- 設定'
on station pqc_fleet secure --name station --operator --domain 7 --address 10.99.0.1 >"$OUT/setup.txt" 2>&1; result 'secure' $?
on station pqc_fleet invite >"$W/invite" 2>&1 &
sleep 2; CODE=$(grep -oE '([A-Z2-7]{4}-){3}[A-Z2-7]{4}' "$W/invite")
T0=$(date +%s%N)
on robot pqc_fleet join 10.99.0.1 "$CODE" --name robot_1 --command /cmd_vel --address 10.99.0.2 >>"$OUT/setup.txt" 2>&1; result "join（$((($(date +%s%N) - T0) / 1000000)) ms）" $?
wait $!

echo '--- 經 VPN'
scene vpn
complete vpn; result 'topic、命令、service、action 都可用' $?
! grep -q 'cmd 9.0' "$OUT/vpn.robot"; result '外人不能移動機器人' $?
grep -q "^seen" "$OUT/vpn.seen" && ! grep -qE "'robot'" "$OUT/vpn.seen"; result '外人看不到機器人的節點' $?
other=$(packets vpn '(src host 192.0.2.1 or src host 192.0.2.2) and not udp port 51820 and not icmp and not igmp')
[ "$other" = 0 ] && [ "$(packets vpn 'udp port 51820')" -gt 100 ]; result "兩台主機只送出 VPN 封包（$(packets vpn 'udp port 51820') 個，其他 $other 個）" $?
echo '--- VPN 中斷'
ip -n station link set wg-station down; ip -n robot link set wg-robot down
scene down
other=$(packets down '(src host 192.0.2.1 or src host 192.0.2.2) and not udp port 51820 and not icmp and not igmp')
[ "$other" = 0 ] && ! complete down; result "通訊停止，沒有改走一般網路（其他封包 $other 個）" $?

echo '--- 只用 DDS Security（classical）'
for h in station:1 robot:2; do on ${h%:*} pqc_fleet network classical --address 192.0.2.${h#*:} >>"$OUT/setup.txt" 2>&1 & [ $h = station:1 ] && wait $!; [ $h = station:1 ] && { on station pqc_fleet serve >"$W/serve" 2>&1 & SERVE=$!; sleep 1; }; done
sleep 4
on station pqc_fleet update >/dev/null 2>&1
python3 - "$W/robot/host.json" <<'P'
import json, sys
print('      robot:', {k: v for k, v in json.load(open(sys.argv[1])).items() if k in ('network', 'address', 'version')})
P
kill $SERVE 2>/dev/null; pkill -f 'pqc_fleet serve'
scene classical
complete classical; result 'topic、命令、service、action 都可用' $?
! grep -q 'cmd 9.0' "$OUT/classical.robot"; result '外人不能移動機器人' $?
echo "      線路上看得到的字樣：$(tcpdump -nr "$OUT/classical.pcap" -w - '(src host 192.0.2.1 or src host 192.0.2.2)' 2>/dev/null | strings | grep -oE 'hello|/chat|cmd_vel|rt/[a-z_]*|/?robot_1|/station|geometry_msgs' | sort | uniq -c | tr '\n' ';')"

echo '--- off'
for h in station robot; do on $h pqc_fleet network off >>"$OUT/setup.txt" 2>&1; done
scene off
other=$(packets off '(src host 192.0.2.1 or src host 192.0.2.2) and udp and not port 51820 and not port 47800')
[ "$other" = 0 ]; result "DDS 沒有離開主機（$other 個封包）" $?
pkill wireguard-go
for h in station robot outsider; do ip netns del $h; done; ip link del pqcbr
exit $FAILED
