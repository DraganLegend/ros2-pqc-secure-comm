#!/usr/bin/env bash
# 用法：j.sh "<env...>" <one.sh 參數...>
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
e=$1; shift; DOCKER_ARGS="--network none --shm-size 512m $e" ./one.sh "$@" | grep -v 'faulthandler\|^exit=0'
