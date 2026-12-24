#!/usr/bin/env python3
"""比對證據檔與實際執行筆數。用法：evidence.py <audit_log> <執行筆數>"""
import json
import sys
n = no_keys = 0
lines = []
try:
    lines = [json.loads(x) for x in open(sys.argv[1])]
except FileNotFoundError:
    pass
for x in lines:
    n += len(x['records'])
    if 'signature' not in x:
        no_keys += len(x['records'])
print(f'執行 {sys.argv[2]} 筆，證據檔有 {n} 筆，缺少 {int(sys.argv[2]) - n} 筆；有紀錄但沒有任何操作端簽章的 {no_keys} 筆')
if len(sys.argv) > 3:
    from ros2_pqc_fast.evidence import check_log
    try:
        print('產品的證據檢查：', sum(1 for _ in check_log(open(sys.argv[1]).read(), open(sys.argv[3], 'rb').read())), '筆可驗證')
    except Exception as exc:
        print('產品的證據檢查：', type(exc).__name__, exc)
