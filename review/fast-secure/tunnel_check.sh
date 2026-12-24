#!/usr/bin/env bash
# 確認線路上看得到什麼，以及 IPsec 中斷時會不會送出明文。在 tunnels_setup.sh 之後執行。
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="${1:?output directory}"
mkdir -p "$OUT"
capture() { # name interface filter condition
  ip netns exec robot timeout 25 tcpdump -i "$2" -w "$OUT/$1.pcap" "$3" 2>/dev/null &
  sleep 1
  python3 "$HERE/measure.py" "$OUT/$1" --rounds 1 --count 300 --rate 100 --only "$4" >"$OUT/$1.log" 2>&1
  wait $!
  echo "$1: $(tcpdump -r "$OUT/$1.pcap" 2>/dev/null | wc -l) packets, not ESP or IKE: $(tcpdump -r "$OUT/$1.pcap" \
    'not (ip proto 50 or udp port 500 or udp port 4500 or arp)' 2>/dev/null | wc -l), identity names in clear: $(strings "$OUT/$1.pcap" | grep -c commander_1)"
}
capture wire veth-r 'udp port 47800' wire_fast_cpp
capture ipsec ips-r 'ip or ip6' ipsec_fast_cpp
# Take the tunnel down and keep sending: the kernel policy must hold the packets back.
pkill -x charon; sleep 1
for who in robot commander; do ip netns exec "$who" ip xfrm state flush; done
echo "peer policies left without charon: $(ip netns exec commander ip xfrm policy | grep -c 'tmpl')"
ip netns exec robot timeout 8 tcpdump -i ips-r -w "$OUT/down.pcap" 'ip or ip6' 2>/dev/null &
sleep 1
ip netns exec commander ping -c 5 -i 0.2 -W 1 203.0.113.1 | tail -2
ip netns exec commander ping -6 -c 3 -i 0.2 -W 1 ff02::1%ips-c 2>&1 | tail -2
wait $!
tcpdump -nr "$OUT/ipsec.pcap" 'not (ip proto 50 or udp port 500 or udp port 4500 or arp)' 2>/dev/null | cut -c1-110 | head -5
echo "down: plaintext packets on the link: $(tcpdump -r "$OUT/down.pcap" 'not (ip proto 50 or udp port 500 or udp port 4500)' 2>/dev/null | wc -l)"
