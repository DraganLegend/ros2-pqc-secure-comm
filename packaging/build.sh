#!/usr/bin/env bash
# Usage: packaging/build.sh humble|jazzy|lyrical [amd64|arm64]     Writes dist/ros-<distro>-pqc-fleet_*.deb
# Needs Docker with buildx. arm64 on an x86 host also needs QEMU registered in binfmt_misc.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DISTRO="${1:?humble, jazzy or lyrical}"; ARCH="${2:-$(dpkg --print-architecture)}"
case "$DISTRO" in
  humble) BASE=ros:humble-ros-base-jammy ;;
  jazzy) BASE=ros:jazzy-ros-base-noble ;;
  lyrical) BASE=ros:lyrical-ros-base ;;
  *) echo "unknown distribution $DISTRO" >&2; exit 1 ;;
esac
CONTEXT="$(mktemp -d)"
git -C "$REPO" ls-files -z -co --exclude-standard -- src/ros2_pqc_fast src/rmw_pqc_cpp src/ros2_pqc_tool packaging LICENSE | (cd "$REPO" && xargs -0 cp --parents -t "$CONTEXT")
if [ -n "${PROXY_CA:-}" ]; then cp "$PROXY_CA" "$CONTEXT/proxy-ca.crt"; else : >"$CONTEXT/proxy-ca.crt"; fi
COMMIT="$(git -C "$REPO" rev-parse --short HEAD)$(git -C "$REPO" diff --quiet HEAD -- src packaging || echo -dirty)"
mkdir -p "$REPO/dist"
docker buildx build --platform "linux/$ARCH" --network host --progress plain \
  --build-arg BASE="$BASE" --build-arg COMMIT="$COMMIT" \
  --build-arg HTTPS_PROXY="${HTTPS_PROXY:-}" --build-arg https_proxy="${HTTPS_PROXY:-}" \
  -f "$CONTEXT/packaging/build.Dockerfile" --output "type=local,dest=$REPO/dist" "$CONTEXT"
ls -l "$REPO/dist"
