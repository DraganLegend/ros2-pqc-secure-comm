#!/usr/bin/env bash
# 用法：run_all.sh [commit...]。約 2 分鐘。先執行 build.sh。
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
O="$(mktemp -d)"; export O
for v in ${@:-80c433b 8a226d5}; do printf "$v %s\n" logic g1 g4 g16 stop x1 x2 x3 x5 x6 x8; done | xargs -P 3 -L1 sh -c './run.sh $0 $1 > $O/$0-$1.txt 2>&1'
for v in ${@:-80c433b 8a226d5}; do echo "########## $v"; for s in logic g1 g4 g16 stop x1 x2 x3 x5 x6 x8; do cat "$O/$v-$s.txt"; done; done
