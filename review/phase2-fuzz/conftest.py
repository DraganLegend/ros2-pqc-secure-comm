import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from hypothesis import HealthCheck, Phase, settings

# EXAMPLES 是樣本數倍率；seed 由 --hypothesis-seed 指定。不用資料庫，因此不留快取，也不重播舊樣本。
# NO_SHRINK 供突變檢查使用：只需知道有沒有失敗，不需要最小反例
phases = [p for p in Phase if not (os.environ.get('NO_SHRINK') and p in (Phase.shrink, Phase.explain))]
settings.register_profile('fuzz', phases=phases, database=None, deadline=None, print_blob=True, report_multiple_bugs=False,
                          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
settings.load_profile('fuzz')
