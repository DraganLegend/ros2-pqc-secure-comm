# Independent probe for P1-37: preserve unrelated entries, drop entries that point
# at the replaced public key, atomic replace with correct modes, refuse invalid store.
import stat, tempfile, sys, yaml
from pathlib import Path
from ros2_pqc_crypto.generate_demo_keys import generate_demo_keys
from ros2_pqc_crypto.key_store import TrustStore

d = Path(tempfile.mkdtemp())
trust = d / 'trust'
ts = trust / 'trust_store.yaml'
priv = d / 'signer' / 'mldsa44_private.key'
pub = trust / 'demo_source_mldsa44_pub.key'   # fixed name the tool always writes

generate_demo_keys(keys_dir=d, source_id='A', key_id='k1', overwrite=False)

# add an unrelated entry B (own file) and a stale entry C reusing the fixed pub file
(trust / 'b_pub.key').write_bytes(pub.read_bytes())
p = yaml.safe_load(ts.read_text())
p['trusted_keys'] += [
    {'source_id':'B','key_id':'k1','sig_scheme':'ML_DSA_44','public_key_path':'b_pub.key','enabled':True},
    {'source_id':'C','key_id':'k1','sig_scheme':'ML_DSA_44','public_key_path':'demo_source_mldsa44_pub.key','enabled':True},
]
ts.write_text(yaml.safe_dump(p, sort_keys=False))

generate_demo_keys(keys_dir=d, source_id='A', key_id='k1', overwrite=True)  # replaces the pub file
entries = {(e['source_id'], e['key_id']) for e in yaml.safe_load(ts.read_text())['trusted_keys']}
assert ('B','k1') in entries, f'unrelated entry B dropped: {entries}'
assert ('A','k1') in entries, f'regenerated A missing: {entries}'
assert ('C','k1') not in entries, f'stale C pointing at replaced file kept: {entries}'
print('preserve/remove OK ->', sorted(entries))

m = lambda f: stat.S_IMODE(f.stat().st_mode)
assert m(priv) == 0o600, oct(m(priv))
assert m(pub)  == 0o644, oct(m(pub))
assert m(ts)   == 0o644, oct(m(ts))
print('modes OK -> priv 0600 pub 0644 store 0644')

store = TrustStore.from_file(ts)
assert ('A','k1') in store._keys and ('C','k1') not in store._keys
print('store reload OK')

ts.write_text('trusted_keys: [not, a, valid, mapping]\n')   # invalid existing store
try:
    generate_demo_keys(keys_dir=d, source_id='A', key_id='k1', overwrite=True)
    print('FAIL: rewrote an invalid store'); sys.exit(1)
except Exception as e:
    print('invalid-store refusal OK ->', type(e).__name__)
print('PROBE PASS')
