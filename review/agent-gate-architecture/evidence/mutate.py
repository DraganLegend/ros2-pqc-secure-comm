"""Switches off one protection of spec.py at a time and expects the tests to notice each time."""
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
OFF = 'if False:'
MUTANTS = [  # (what is switched off, text in spec.py, replacement)
    ('label in the signed message', 'return LABEL + frame(', 'return frame('),
    ('length prefixes', "b''.join(len(field).to_bytes(4, 'big') + field for", "b''.join(field for"),
    ('suite id in the signed message', "LABEL + frame(suite.to_bytes(2, 'big'), kid", 'LABEL + frame(kid'),
    ('key id in the signed message', 'kid.encode(), role.encode(), kind', 'role.encode(), kind'),
    ('role in the signed message', 'role.encode(), kind.encode(), payload)', 'kind.encode(), payload)'),
    ('kind in the signed message', 'kind.encode(), payload)', 'payload)'),
    ('payload in the signed message', 'kind.encode(), payload)', "kind.encode(), b'')"),
    ('second half of a hybrid', 'in zip(suite.parts, record', 'in zip(suite.parts[:1], record'),
    ('first half of a hybrid', "in zip(suite.parts, record['publics'], env['sig']):",
     "in list(zip(suite.parts, record['publics'], env['sig']))[-1:]:"),
    ('number of signatures', "if len(env['sig']) != len(suite.parts):", OFF),
    ('suite must be that of the key list', "if env['suite'] != record['suite']:", OFF),
    ('role of the key', "if record['role'] != role or env['role'] != role:", OFF),
    ('role: only the envelope is asked', "if record['role'] != role or env['role'] != role:", "if env['role'] != role:"),
    ('kind', "if env['kind'] != kind:", OFF),
    ('revocation', "if env['kid'] in keys.revoked:", OFF),
    ('first version of a key', "if keys.version < record['first'] or record", 'if record'),
    ('last version of a key', "keys.version >= record['end']:", 'False:'),
    ('minimum suite', 'if suite.level < keys.minimum[role]:', OFF),
    ('envelope fields', 'if {name: type(value) for name, value in env.items()} != ENVELOPE:', OFF),
    ('duplicate names in JSON', 'if len(dict(pairs)) != len(pairs):', OFF),
    ('NaN in JSON', "raise Refused('format', name)", 'return 0'),
    ('FIDO2: challenge', "or said['challenge'] != challenge", ''),
    ('FIDO2: origin', "said['origin'] != Fido2Emulation.ORIGIN or ", ''),
    ('FIDO2: person present and checked', 'if authenticator[32] & 5 != 5:', OFF),
    ('FIDO2: PIN or fingerprint', 'if authenticator[32] & 5 != 5:', 'if authenticator[32] & 1 != 1:'),
    ('key list rollback', "if current and content['version'] <= current.version:", OFF),
    ('key list with the same number', "content['version'] <= current.version", "content['version'] < current.version"),
    ('key id belongs to the key', "if record['kid'] != key_id(record['suite'], publics):", OFF),
    ('one key, one role', 'if seen & set(publics):', OFF),
    ('revocation survives a new key list', 'current.revoked if current else ()', '()'),
    ('witness: continuation only', "if strict(strict(line)['payload'])['prev'] != head:", OFF),
    ('witness: checkpoint line of the gate', "verify(keys, new_lines[-1], 'gate', 'checkpoint')", 'pass'),
    ('audit: complete last line', "self.problem('torn', 'the last line is not complete')", 'pass'),
    ('audit: chain', "if body['prev'] != previous:", OFF),
    ('audit: signature of the gate', "verify(self.keys, line, 'gate', kind)", 'pass'),
    ('audit: known kinds', 'if kind not in KINDS:', OFF),
    ('audit: epoch used before', "if body['epoch'] in self.epochs:", OFF),
    ('audit: epoch changes only at boot', "if body['epoch'] != self.epoch:", OFF),
    ('audit: a boot ends old decisions', 'self.requests, self.decisions = {}, {}', 'pass'),
    ('audit: clock', "if body['t'] < self.t:", OFF),
    ('audit: signature of the agent', "payload = verify(self.keys, body['signed'], 'agent', 'request')",
     "payload = strict(body['signed'])['payload']"),
    ('audit: request counter', "if request['n'] <= self.counters.get(request['session'], 0):", OFF),
    ('audit: signature of the approver', "answer = strict(verify(self.keys, body['signed'], 'approver', 'approval'))",
     "answer = strict(strict(body['signed'])['payload'])"),
    ('audit: a ticket lives once', 'if which in self.tickets:', OFF),
    ('audit: ticket epoch at the answer', "self.problem('ticket-epoch', 'answer to a ticket from before a restart')", 'pass'),
    ('audit: ticket epoch at the start', "self.problem('ticket-epoch', 'started with a ticket from before a restart')", 'pass'),
    ('audit: late answer', "if body['t'] > asked + ticket['expires_in_ms']:", OFF),
    ('audit: first answer counts', "self.answers.setdefault(answer['digest'], (answer['decision'], body['t'], "
     "strict(body['signed'])['kid']))",
     "self.answers[answer['digest']] = (answer['decision'], body['t'], strict(body['signed'])['kid'])"),
    ('audit: decision needs a request', "if body['request'] not in self.requests:", OFF),
    ('audit: start needs a decision', "if decision is None or decision['decision'] != 'allow':", 'if decision is None:'),
    ('audit: agent revoked before the start', "if self.requests.get(body['request']) in self.keys.revoked:", OFF),
    ('audit: approver revoked before the start', 'if person in self.keys.revoked:', OFF),
    ('audit: one start per request', "if body['request'] in self.started:", OFF),
    ('audit: started what was decided', "if body['action'] != decision['action']:", OFF),
    ('audit: approval needed', "if decision['class'] in NEEDS_APPROVAL:", OFF),
    ('audit: supervised needs approval too', "NEEDS_APPROVAL = ('approve', 'supervised')", "NEEDS_APPROVAL = ('approve',)"),
    ('audit: the answer was yes', "if answer != 'approve':", 'if answer is None:'),
    ('audit: one use of an approval', 'if which in self.used:', OFF),
    ('audit: ticket belongs to the request', "if ticket['request'] != body['request'] or ticket", 'if ticket'),
    ('audit: ticket names this action', "or ticket['action'] != body['action']:", ':'),
    ('audit: end of the ticket at the start', "min(asked + ticket['expires_in_ms'], answered + START_WITHIN_MS)",
     'answered + START_WITHIN_MS'),
    ('audit: 10 s after the answer', "min(asked + ticket['expires_in_ms'], answered + START_WITHIN_MS)",
     "asked + ticket['expires_in_ms']"),
    ('audit: count in a checkpoint line', "if body['count'] != self.number - 1 or body", 'if body'),
    ('audit: missing checkpoint', "raise Refused('no-checkpoint', 'nobody but the gate says where this log ends')", 'return'),
    ('audit: signature of the witness', "point = strict(verify(self.keys, checkpoint, 'witness', 'checkpoint'))",
     "point = strict(strict(checkpoint)['payload'])"),
    ('audit: missing tail', "raise Refused('tail', f\"{point['count'] - len(lines)} lines are missing at the end\")", 'return'),
    ('audit: head is the anchored one', "if digest(lines[point['count'] - 1]) != point['head']:", OFF),
    ('audit: newest known key list', 'if not self.keys or self.keys.version < known_version:', OFF),
]


RUN = """import sys, types
sys.path.insert(0, '.')
spec = sys.modules['spec'] = types.ModuleType('spec')
exec(compile(sys.stdin.buffer.read().decode(), 'spec.py', 'exec'), spec.__dict__)
import pytest
sys.exit(pytest.main(['-q', '--tb=no', '-x', '-p', 'no:cacheprovider', 'test_spec.py']))"""


def run(source: str) -> tuple:
    """(exit code of pytest, names of the tests that failed). The changed text goes to the test process through a pipe;
    nothing is written, so nothing has to be deleted."""
    done = subprocess.run([sys.executable, '-B', '-c', RUN], input=source, cwd=HERE, capture_output=True, text=True,
                          encoding='utf-8', timeout=50, env={**os.environ, 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'})
    return done.returncode, sorted(set(re.findall(r'^FAILED test_spec\.py::(\w+)', done.stdout, re.M)))


def main() -> int:
    began, source, mutated = time.monotonic(), (HERE / 'spec.py').read_text(), []
    for name, old, new in MUTANTS:
        if source.count(old) != 1:
            sys.exit(f'{name}: the text is there {source.count(old)} times, expected once')
        mutated.append(source.replace(old, new))
        compile(mutated[-1], name, 'exec')
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        clean, *results = pool.map(run, [source, *mutated])
    if clean[0] != 0:
        sys.exit(f'the tests fail without any mutation: {clean[1]}')
    missed = 0
    for (name, *_), (code, failed) in zip(MUTANTS, results):
        caught = code == 1 and failed  # 1 = tests ran and some failed; anything else is a broken mutant, not a caught one
        missed += not caught
        print(f"{'caught' if caught else 'MISSED'}  {name}: {', '.join(failed) or 'nothing'}")
    print(f'{len(MUTANTS) - missed} of {len(MUTANTS)} mutants caught in {time.monotonic() - began:.0f} s')
    return bool(missed)


if __name__ == '__main__':
    sys.exit(main())
