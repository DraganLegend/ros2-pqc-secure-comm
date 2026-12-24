#!/usr/bin/env bash
# 用法：run.sh <版本> <logic | e2e 情境>。版本 80c433b 為修正後，8a226d5 為修正前。
# 先執行 review/env/setup.sh 與本目錄的 build.sh。
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; V=$1; shift
C="python3 /t/e2e.py $*"; [ "$1" = logic ] && C="python3 /t/logic.py /tmp/keys"; [ "$1" = sigterm ] && C="python3 /t/sigterm.py /tmp/keys ${2:-50} ${3:-signer}"; [ "$1" = state ] && C="python3 /t/state_logic.py /tmp/keys"; [ "$1" = state_e2e ] && C="bash /t/state_e2e.sh /tmp/keys"; [ "$1" = state_fsync ] && C="bash /t/state_fsync.sh /tmp/keys"; [ "$1" = state_race ] && C="python3 /t/state_race.py"; [ "$1" = lostwake ] && C="python3 /t/lostwake.py /tmp/keys"; [ "$1" = hardening ] && C="python3 /t/hardening.py /tmp/keys"; [ "$1" = respawn ] && C="python3 /t/respawn.py /tmp/keys ${2:-10}"; [ "$1" = future_seq ] && C="python3 /t/future_seq.py /tmp/keys"; [ "$1" = recheck ] && C="python3 /t/recheck.py /tmp/keys"
docker run --rm --init --network none -e FASTRTPS_DEFAULT_PROFILES_FILE=/t/udp.xml -e PYTHONWARNINGS=ignore \
  -e PYTHONDONTWRITEBYTECODE=1 -v "$HERE:/t:ro" "pqc-t:$V" bash -c "
  source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash
  ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /tmp/keys --overwrite >/dev/null 2>&1
  timeout -k 5 110 $C; echo exit=\$?" 2>&1 | grep -vE 'faulthandler|Publisher already registered'
