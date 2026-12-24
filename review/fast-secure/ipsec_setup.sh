#!/usr/bin/env bash
# 在兩個 network namespace（robot、commander）之間建立後量子 IPsec。需要 root、核心 ESP 與 strongSwan 6.2.0 以上。
# 用法：ipsec_setup.sh <robot 位址> <commander 位址>，兩端的介面與位址要先設好。
set -euo pipefail
umask 077
ROBOT="$1" COMMANDER="$2"
DIR="$(mktemp -d)"
PROPOSAL=x25519-ke1_mlkem768
for who in robot commander; do
  mkdir -p "$DIR/$who/run" "$DIR/$who/swanctl/"{private,x509,x509ca}
  # 複合金鑰：ML-DSA-65 與 Ed25519 都要被攻破，身分才會被冒用。
  pki --gen --type mldsa65+ed25519 >"$DIR/$who/swanctl/private/own.der"
  pki --self --type priv --in "$DIR/$who/swanctl/private/own.der" --dn "CN=$who" --san "$who" >"$DIR/$who/swanctl/x509/$who.der"
done
cp "$DIR/robot/swanctl/x509/robot.der" "$DIR/commander/swanctl/x509/"
cp "$DIR/commander/swanctl/x509/commander.der" "$DIR/robot/swanctl/x509/"
for who in robot commander; do
  if [ "$who" = robot ]; then own=$ROBOT other=$COMMANDER peer=commander; else own=$COMMANDER other=$ROBOT peer=robot; fi
  cat >"$DIR/$who/strongswan.conf" <<EOF
charon {
  load_modular = no
  max_packet = 30000
  plugins { vici { socket = unix://$DIR/$who/run/vici } }
  filelog { log { path = $DIR/$who/log
    default = 1 } }
}
swanctl { load = pem pkcs1 pkcs8 x509 pubkey openssl ml compsigs random nonce }
EOF
  cat >"$DIR/$who/swanctl/swanctl.conf" <<EOF
connections {
  peer {
    version = 2
    local_addrs = $own
    remote_addrs = $other
    proposals = aes256gcm16-prfsha384-$PROPOSAL     # 沒有其他選項，不能降級
    rekey_time = 1h
    local { auth = pubkey
      certs = $who.der
      id = $who }
    remote { auth = pubkey
      certs = $peer.der
      id = $peer }
    children {
      all {
        mode = transport
        esp_proposals = aes256gcm16-$PROPOSAL-esn
        rekey_time = 20m
        start_action = trap                          # 沒有 SA 時核心會擋下封包，不會送出明文
        dpd_action = trap
      }
    }
  }
}
EOF
  # 核心的最後一道規則：這個介面上沒有經過 IPsec 的 IP 封包一律丟棄，charon 停止或還沒啟動時也一樣。
  # charon 自己的 IKE socket 會要求核心不套用規則，所以仍可握手。
  dev="$(ip netns exec "$who" ip -o -4 addr show to "$own" | awk '{print $2; exit}')"
  for dir in out in; do
    for all in 0.0.0.0/0 ::/0; do
      ip netns exec "$who" ip xfrm policy add src $all dst $all dev "$dev" dir $dir action block priority 4000000000
    done
  done
  STRONGSWAN_CONF="$DIR/$who/strongswan.conf" ip netns exec "$who" unshare -m bash -c \
    "mount --bind '$DIR/$who/run' /run && mount --make-private /run 2>/dev/null; exec /usr/libexec/ipsec/charon" \
    >"$DIR/$who/out" 2>&1 &
done
for who in robot commander; do
  for _ in $(seq 50); do [ -S "$DIR/$who/run/vici" ] && break; sleep 0.1; done
  STRONGSWAN_CONF="$DIR/$who/strongswan.conf" SWANCTL_DIR="$DIR/$who/swanctl" \
    ip netns exec "$who" swanctl --load-all --uri "unix://$DIR/$who/run/vici"
done
echo "$DIR" >/tmp/ipsec.dir
STRONGSWAN_CONF="$DIR/commander/strongswan.conf" ip netns exec commander \
  swanctl --initiate --child all --uri "unix://$DIR/commander/run/vici" || true
STRONGSWAN_CONF="$DIR/commander/strongswan.conf" ip netns exec commander swanctl --list-sas --uri "unix://$DIR/commander/run/vici"
