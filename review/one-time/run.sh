#!/usr/bin/env bash
# 用法：run.sh <commit> [情境...]。情境見 scenarios.sh。先執行 build.sh <commit>。
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; V=$1; shift
docker run --rm --init --network none --shm-size 256m --cap-add NET_ADMIN -v "$HERE:/t:ro" "pqc-ots:$V" bash /t/scenarios.sh "$@" 2>&1 | grep -v faulthandler
