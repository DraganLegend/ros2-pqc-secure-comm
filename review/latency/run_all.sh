#!/usr/bin/env bash
# 在容器內依序執行全部實驗，不平行，避免互相競爭 CPU。約 40 至 45 分鐘。
source /src/review/latency/prepare.sh
R=/src/review/latency; O=${1:-/tmp/lat}
python3 $R/run_matrix.py $O/cold 30 cold cold_nocrypto cold_precrypto matched cold_1cpu cold_burn8
python3 $R/run_matrix.py $O/warm 10 warm warm_nocrypto warm_1cpu warm_burn8
python3 $R/run_matrix.py $O/ann 30 ann20 ann100 ann300
python3 $R/run_matrix.py $O/ack 30 ack10 ack70 ack200
python3 $R/run_matrix.py $O/inject 10 inject_cb165 inject_spin1500
bash $R/run_product_bench.sh $O/product 20
echo ALL_DONE
