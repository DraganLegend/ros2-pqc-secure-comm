#!/usr/bin/env bash
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NET="canon-rebut-$$"; docker network create "$NET" >/dev/null
trap 'docker network rm "$NET" >/dev/null' EXIT
docker run --rm --network "$NET" -v "$REPO:/src:ro" "${IMAGE:-ros2-pqc-review:humble}" bash /src/review/canonical-rebuttal/in_container.sh
