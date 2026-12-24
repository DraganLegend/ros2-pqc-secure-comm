#!/usr/bin/env bash
# 建立兩個 network namespace（robot、commander），以 veth 相連，再疊上 wireguard-go 隧道。
# 需要 root、NET_ADMIN、SYS_ADMIN 與 /dev/net/tun。veth: 192.0.2.0/24，隧道: 10.99.0.0/24。
set -euo pipefail
umask 077
DIR="$(mktemp -d)"
ip link add veth-r type veth peer name veth-c
n=1
for who in robot commander; do
  ip netns add "$who"
  ip link set "veth-${who:0:1}" netns "$who"
  ip -n "$who" addr add "192.0.2.$n/24" dev "veth-${who:0:1}"
  ip -n "$who" link set "veth-${who:0:1}" up
  ip -n "$who" link set lo up
  wg genkey >"$DIR/$who.key"
  wg pubkey <"$DIR/$who.key" >"$DIR/$who.pub"
  ip netns exec "$who" wireguard-go "wg-$who" >"$DIR/$who.log" 2>&1
  ip -n "$who" addr add "10.99.0.$n/24" dev "wg-$who"
  ip -n "$who" link set "wg-$who" up
  n=$((n + 1))
done
ip netns exec robot wg set wg-robot private-key "$DIR/robot.key" listen-port 51820 \
  peer "$(cat "$DIR/commander.pub")" allowed-ips 10.99.0.2/32 endpoint 192.0.2.2:51820
ip netns exec commander wg set wg-commander private-key "$DIR/commander.key" listen-port 51820 \
  peer "$(cat "$DIR/robot.pub")" allowed-ips 10.99.0.1/32 endpoint 192.0.2.1:51820
ip netns exec commander ping -c 3 -i 0.2 10.99.0.1
ip netns exec commander wg show wg-commander latest-handshakes
