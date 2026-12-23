#!/usr/bin/env bash
# 在審查映像上加裝固定版本的測試工具。需先執行 review/env/setup.sh。
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
docker build -q --network host --build-arg HTTPS_PROXY="${HTTPS_PROXY:-}" -t ros2-pqc-fuzz:humble -f - "$HERE" <<'DOCKER'
FROM ros2-pqc-review:humble
COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --no-cache-dir --no-deps --only-binary :all: --cert /etc/ssl/certs/ca-certificates.crt -r /tmp/requirements.txt
DOCKER
