"""在容器 /tmp 產生測試金鑰。trust store 另加兩個同公鑰的身分，用來測身分綁定與視窗隔離。"""
import yaml
from ros2_pqc_crypto.generate_demo_keys import generate_demo_keys
generate_demo_keys(keys_dir='/tmp/replay-keys', source_id='demo_source', key_id='demo_mldsa44_key_1', overwrite=False)
p = '/tmp/replay-keys/trust/trust_store.yaml'
d = yaml.safe_load(open(p))
base = d['trusted_keys'][0]
d['trusted_keys'] += [dict(base, key_id='alias_key'), dict(base, source_id='source_b')]
yaml.safe_dump(d, open(p, 'w'))
