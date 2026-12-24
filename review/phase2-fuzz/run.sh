#!/usr/bin/env bash
# 主機端執行入口。需先執行 review/env/setup.sh。用法：run.sh {tests|mutation} [輸出目錄]
# repo 以唯讀掛載；建置、金鑰、corpus 與突變副本都只在容器內。每次使用專屬 docker network，各工作使用不同 ROS_DOMAIN_ID。
set -uo pipefail
MODE="${1:-tests}"; OUT="${2:-$(mktemp -d)}"; mkdir -p "$OUT"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
ID="pqc-fuzz-$$"; IN=/src/review/phase2-fuzz/in_container.sh; SEED="${SEED:-20261223}"
"$HERE/image.sh" >/dev/null || exit 1
docker network create "$ID" >/dev/null || exit 1
docker run -d --rm --name "$ID" --network "$ID" -v "$REPO:/src:ro" ros2-pqc-fuzz:humble sleep 3600 >/dev/null || exit 1
trap 'docker stop -t 1 "$ID" >/dev/null; docker network rm "$ID" >/dev/null' EXIT
docker exec "$ID" bash -c 'mkdir -p /ros2_ws/src /tmp/out /tmp/seq1 /tmp/seq2 /tmp/seq3 /tmp/cdr1 /tmp/cdr2 && cp -r /src/src/. /ros2_ws/src/ \
  && cd /ros2_ws && source /opt/ros/humble/setup.bash && colcon build --symlink-install' >"$OUT/build.txt" 2>&1 || { tail "$OUT/build.txt"; exit 1; }

FAIL=0
job() { # 名稱 domain 命令...
  local name=$1 dom=$2 t=$SECONDS rc; shift 2
  { echo "\$ ROS_DOMAIN_ID=$dom EXAMPLES=${EXAMPLES:-1} $*"
    docker exec -e ROS_DOMAIN_ID="$dom" -e EXAMPLES="${EXAMPLES:-1}" -e ARTIFACTS=/tmp/out -e FUZZ_STATS="/tmp/out/$name.json" "$ID" "$IN" "$@" 2>&1
    echo "exit=$?"; } | grep -vE '^sequence size exceeds|^INFO: Instrumenting|faulthandler is disabled|(REDUCE|NEW|pulse) +cov' >"$OUT/$name.txt"
  rc=$(tail -1 "$OUT/$name.txt"); echo "$rc $((SECONDS - t))s $name"
}
pt=(python3 -m pytest -q -rx -s -p no:cacheprovider --hypothesis-show-statistics)
fz() { echo "python3 fuzz_atheris.py $1 -seed=$2 -runs=$3 -max_len=3000 -print_final_stats=1 -artifact_prefix=/tmp/out/$1-$2-"; }

if [ "$MODE" = tests ]; then
  { job props_harness 1 "${pt[@]}" --hypothesis-seed="$SEED" test_harness.py
    job props_canonical_a 1 "${pt[@]}" --hypothesis-seed="$SEED" test_canonical_props.py -k 'spec_encoder or deterministic or long'; } &
  job props_canonical_b 1 "${pt[@]}" --hypothesis-seed="$SEED" test_canonical_props.py -k 'reversible or refused' &
  job props_canonical_c 1 "${pt[@]}" --hypothesis-seed="$SEED" test_canonical_props.py -k 'bound' &
  job props_verifier 2 "${pt[@]}" --hypothesis-seed="$SEED" test_verifier_props.py & wait
  job fuzz_sequence_1 3 $(fz sequence 1 50000) /tmp/seq1 &
  job fuzz_sequence_2 3 $(fz sequence 2 50000) /tmp/seq2 &
  job fuzz_cdr_1 3 $(fz cdr 1 120000) /tmp/cdr1 &
  job fuzz_cdr_2 3 $(fz cdr 2 120000) /tmp/cdr2 & wait
  job fuzz_canonical 3 $(fz canonical 1 400000) &
  job live_props_1 11 "${pt[@]}" --hypothesis-seed="$SEED" test_live_props.py &
  job live_cdr_1 12 python3 live_cdr_fuzz.py 1 6000 /tmp/cdr1 & wait
  # 已知失敗的實際樣貌：關閉 xfail，預期 exit=1，且恰好 1 與 4 筆失敗
  { job known_failures_logic 15 "${pt[@]}" --runxfail --tb=short --hypothesis-seed="$SEED" test_verifier_props.py -k strict
    job known_failures_live 15 "${pt[@]}" --runxfail --tb=short --hypothesis-seed="$SEED" test_live_props.py -k strict; } &
  EXAMPLES=0.2 job coverage 16 bash -c 'cd /tmp && export PYTHONPATH="$PYTHONPATH:$0" COVERAGE_FILE=/tmp/cov && python3 -m coverage run --branch --source=ros2_pqc_crypto,ros2_pqc_verifier -m pytest -q -p no:cacheprovider --hypothesis-seed=1 "$0"/test_canonical_props.py "$0"/test_verifier_props.py && python3 -m coverage report -m' /src/review/phase2-fuzz &
  job live_props_2 13 "${pt[@]}" --hypothesis-seed=$((SEED + 1)) test_live_props.py &
  job live_cdr_2 14 python3 live_cdr_fuzz.py 2 6000 /tmp/cdr2 & wait
else
  for i in 0 1 2 3; do job "mutation_$i" 1 python3 mutation_check.py $i/4 & done; wait
fi
docker cp -q "$ID:/tmp/out/." "$OUT/"
if [ "$MODE" = tests ] && ! { grep -q '^1 failed, [0-9]* deselected in' "$OUT/known_failures_logic.txt" \
  && grep -q '^4 failed, [0-9]* deselected in' "$OUT/known_failures_live.txt"; }; then echo '已知失敗的數量改變，請看 known_failures_*.txt'; FAIL=1; fi
if grep -LE '^exit=0$' "$OUT"/{props,fuzz,live,mutation}_*.txt 2>/dev/null | grep .; then echo '以上工作失敗'; FAIL=1; fi
echo "輸出：$OUT"; exit $FAIL
