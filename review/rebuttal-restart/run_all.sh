#!/usr/bin/env bash
# 主機執行，約 6 分鐘。先跑 review/env/setup.sh。結果寫到 stdout。
# 原報告的 harness 取自 commit b381243（git archive 到暫存目錄，不改對方檔案）。
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
REPO="$(cd ../.. && pwd)"; export ORIG="$(mktemp -d)"; HERE=$PWD; export HERE
docker build -q --network host --build-arg http_proxy="${HTTP_PROXY:-}" --build-arg https_proxy="${HTTPS_PROXY:-}" \
  -t ros2-pqc-ttl:humble -f ../ttl-clock/Dockerfile "$REPO/src" >/dev/null || exit 1
git -C "$REPO" archive b381243 review/restart src | tar -x -C "$ORIG"
orig() { docker run --rm --init --network none --shm-size 512m -v "$ORIG:/src:ro" -v "$HERE:/t:ro" -e PYTHONWARNINGS=ignore \
  ros2-pqc-ttl:humble bash -c "source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash
  ros2 run ros2_pqc_crypto pqc_generate_demo_keys --keys-dir /ros2_ws/src/keys --overwrite >/dev/null 2>&1
  timeout 100 python3 /t/orig_depth.py $1" 2>&1 | grep '^原'; }
export -f orig
X=-eX=1; D10=-eDEPTH=10; D100=-eDEPTH=100; D1000=-eDEPTH=1000
echo '===== R-06：SIGKILL 後恢復（平行 4，各自獨立 IPC）====='
{ printf 'orig %s\n' 10 10 1000 1000
  printf './j.sh %s\n' "$D10 default shm echo KILL 6" "$D10 default shm verifier KILL 6" "$D10 default shm verifier INT 6" \
    "$D100 default shm echo KILL 6" "$D100 default shm echo KILL 6" "$D1000 default shm echo KILL 6" \
    "$D1000 default shm verifier KILL 6" "$D1000 udp shm verifier KILL 6" \
    "$X default rebut r06 12" "$X default rebut r06 12" "$X udp rebut r06 12"; } | xargs -P 4 -I{} bash -c '{}'
echo '===== R-02：時間敏感，逐一執行 ====='
./j.sh $X default rebut r02 INT 0 20; ./j.sh $X default rebut r02 KILL 0 8
./j.sh $X udp rebut r02 KILL 0 12; ./j.sh $X udp rebut r02 KILL 0.1 12
echo '===== 其餘（平行 3）====='
printf './j.sh %s\n' "$X udp rebut keys" "$X udp rebut r01" "$X udp rebut r03" "$X udp rebut r04 6" "$X udp rebut r05" \
  "$X udp rebut r09" "$X default rebut r10" "$X udp rebut quiet" "$X udp rebut r01long" | xargs -P 3 -I{} bash -c 'o="$({})"; echo "$o"'
