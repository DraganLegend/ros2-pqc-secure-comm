#!/usr/bin/env bash
# 建立審查用映像：ROS 2 Humble (jammy) + liboqs 0.14.0 + liboqs-python。
# 直接沿用 repo 根目錄的 Dockerfile，只在記憶體中做兩項轉換，不修改原檔：
#   1. 略去 `rm -rf /var/lib/apt/lists/*`（專案規則禁止批次刪除；只影響映像大小）
#   2. 把未固定版本的 liboqs-python 固定到 2026-12-23 的 HEAD
# 雲端環境的 HTTPS proxy 會重簽 TLS，因此先做一個只多了 proxy CA 的 base image。
set -euo pipefail

BASE_IMAGE='ros:humble-ros-base-jammy@sha256:c9216ad36f6d7c69994cb192df28f6d325766dc2e0851f0c2809f438d7e5c221'
OQS_PY_COMMIT='7a788e3fe4c50f5f96b2f0637cc469d85a5b0b71'
IMAGE="${IMAGE:-ros2-pqc-review:humble}"
PROXY_CA="${PROXY_CA:-/root/.ccr/agent-proxy-ca.crt}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WORK="$(mktemp -d)"

if ! docker info >/dev/null 2>&1; then
  echo '[setup] starting dockerd'
  setsid nohup dockerd >"$WORK/dockerd.log" 2>&1 &
  for _ in $(seq 30); do docker info >/dev/null 2>&1 && break; sleep 1; done
  docker info >/dev/null
fi

mkdir "$WORK/base"
if [ -f "$PROXY_CA" ]; then cp "$PROXY_CA" "$WORK/base/proxy-ca.crt"; else : >"$WORK/base/proxy-ca.crt"; fi
docker build -t ros2-pqc-review-base:humble -f - "$WORK/base" <<DOCKER
FROM $BASE_IMAGE
COPY proxy-ca.crt /usr/local/share/ca-certificates/proxy-ca.crt
RUN update-ca-certificates
DOCKER

sed -e '/^ *&& rm -rf \/var\/lib\/apt\/lists\/\*$/d' \
    -e 's/^    libssl-dev \\$/    libssl-dev/' \
    -e "s#git clone --depth 1 https://github.com/open-quantum-safe/liboqs-python.git#git clone https://github.com/open-quantum-safe/liboqs-python.git \&\& git -C liboqs-python checkout $OQS_PY_COMMIT#" \
    "$REPO/Dockerfile" >"$WORK/Dockerfile"
diff "$REPO/Dockerfile" "$WORK/Dockerfile" || true
grep -q "$OQS_PY_COMMIT" "$WORK/Dockerfile"

mkdir "$WORK/ctx"
docker build --network host \
  --build-arg HTTPS_PROXY="${HTTPS_PROXY:-}" --build-arg https_proxy="${HTTPS_PROXY:-}" \
  --build-context "ros:humble-ros-base-jammy=docker-image://ros2-pqc-review-base:humble" \
  --progress plain -t "$IMAGE" -f "$WORK/Dockerfile" "$WORK/ctx"
echo "[setup] built $IMAGE"
