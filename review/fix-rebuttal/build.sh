#!/usr/bin/env bash
# 用法：build.sh [commit...]。建立各版本的測試映像；以 git archive 取出，不改對方分支。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
for c in ${@:-80c433b 8a226d5 c965a7e}; do
  d="$(mktemp -d)"; git archive "$c" src | tar -x -C "$d"
  docker build -q --network host --build-arg http_proxy="${HTTP_PROXY:-}" --build-arg https_proxy="${HTTPS_PROXY:-}" \
    -t "pqc-t:$c" -f review/ttl-clock/Dockerfile "$d/src"
done
