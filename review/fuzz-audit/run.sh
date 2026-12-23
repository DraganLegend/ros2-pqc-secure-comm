#!/usr/bin/env bash
# 主機執行。需先跑過 ed416eb 的 review/env/setup.sh 與 review/phase2-fuzz/image.sh。約 3 分鐘。
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/../.."; T=ed416eb; N="pqc-audit-$$"
docker network create "$N" >/dev/null
docker run -d --rm --init --name "$N" --network "$N" --shm-size 1g -v "$HERE:/audit:ro" ros2-pqc-fuzz:humble sleep 1800 >/dev/null
trap 'docker stop -t 1 "$N" >/dev/null; docker network rm "$N" >/dev/null' EXIT
docker exec "$N" mkdir -p /src
git archive "$T" | docker exec -i "$N" tar x -C /src
git show a86692b:review/phase2-fuzz/live.py | docker exec -i "$N" tee /tmp/live_old.py >/dev/null
docker exec -i "$N" tee /tmp/shim.c >/dev/null <"$HERE/../n01-rebuttal/shim.c"
docker exec "$N" bash /audit/in_container.sh
