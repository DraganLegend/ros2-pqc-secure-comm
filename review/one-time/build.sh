#!/usr/bin/env bash
# 用法：build.sh <commit>。以 git archive 取出，不改對方的分支。先執行 review/env/setup.sh。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
D="$(mktemp -d)"; git archive "$1" src review/fast-secure | tar -x -C "$D"
docker build -q -t pqc-fast-base -f "$D/review/fast-secure/Dockerfile" "$D/review/fast-secure"
docker build -t "pqc-ots:$1" -f review/one-time/Dockerfile "$D"
