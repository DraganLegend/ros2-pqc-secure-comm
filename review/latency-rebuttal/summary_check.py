"""用未修改的 scripts/run_and_plot_benchmark.py 的 build_summary 處理有遺失與有失敗的 CSV（LAT-05）。用法：summary_check.py <repo> <csv...>"""
import importlib.util, sys
import pandas as pd
s = importlib.util.spec_from_file_location('b', sys.argv[1] + '/scripts/run_and_plot_benchmark.py'); b = importlib.util.module_from_spec(s); sys.modules['b'] = b; s.loader.exec_module(b)
for f in sys.argv[2:]:
    d = pd.read_csv(f); d['e2e_ms'] = d['e2e_ns'] / 1e6; r = b.summarize_mode('app_sig', d)
    print(f.split('/')[-1], 'CSV 筆數', len(d), 'samples', r['samples'], 'success_rate %.1f' % r['success_rate'], '進入百分位數的筆數', len(b.positive_latency(d)))
