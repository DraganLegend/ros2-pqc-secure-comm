#!/usr/bin/env bash
# 用法：run.sh <commit> <ring|predictor|python>。先以 ../one-time/build.sh <commit> 建映像。
HERE="$(cd "$(dirname "$0")" && pwd)"; V=$1; shift
docker run --rm --init --network none --shm-size 256m -v "$HERE:/p:ro" -v "$HERE/../one-time:/t:ro" "pqc-ots:$V" bash /p/inside.sh "$@" 2>&1
