#!/usr/bin/env bash
# 在 wg_setup.sh 之後執行：再加上核心 WireGuard（10.98.0.0/24，含預先共享金鑰）與後量子 IPsec（203.0.113.0/24）。
set -euo pipefail
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"
DIR="$(mktemp -d)"
wg genpsk >"$DIR/psk"
n=1
for who in robot commander; do
  ip -n "$who" link add "kwg-$who" type wireguard
  ip -n "$who" addr add "10.98.0.$n/24" dev "kwg-$who"
  wg genkey >"$DIR/$who.key"
  wg pubkey <"$DIR/$who.key" >"$DIR/$who.pub"
  n=$((n + 1))
done
ip netns exec robot wg set kwg-robot private-key "$DIR/robot.key" listen-port 51821 \
  peer "$(cat "$DIR/commander.pub")" preshared-key "$DIR/psk" allowed-ips 10.98.0.2/32 endpoint 192.0.2.2:51821
ip netns exec commander wg set kwg-commander private-key "$DIR/commander.key" listen-port 51821 \
  peer "$(cat "$DIR/robot.pub")" preshared-key "$DIR/psk" allowed-ips 10.98.0.1/32 endpoint 192.0.2.1:51821
for who in robot commander; do ip -n "$who" link set "kwg-$who" up; done
ip netns exec commander ping -c 3 -i 0.2 10.98.0.1

ip link add ips-r type veth peer name ips-c
n=1
for who in robot commander; do
  ip link set "ips-${who:0:1}" netns "$who"
  ip -n "$who" addr add "203.0.113.$n/24" dev "ips-${who:0:1}"
  ip -n "$who" link set "ips-${who:0:1}" up
  n=$((n + 1))
done
bash "$HERE/ipsec_setup.sh" 203.0.113.1 203.0.113.2
ip netns exec commander ping -c 3 -i 0.2 203.0.113.1
