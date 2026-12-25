"""Checks the evidence that this host keeps: every command it accepted, with the signature of the operator station.

Accepted means that the signature, the age and the order were right. A node that is busy or has stopped may still drop such
a command, so the evidence proves who sent it, not that the robot moved."""
import hashlib
import re
import struct
import time

from ros2_pqc_fast.evidence import Order, check_line, parse, topic_of

from .common import printable


def run(host, show: bool, say=print) -> int:
    """Returns the number of problems."""
    problems, keys = 0, {}
    for path in (host.root / 'evidence-keys').glob('*.pub'):
        owner, key_id = path.stem.split('.', 1)
        keys[owner, key_id] = path.read_bytes()
    logs = {}
    for path in host.evidence().glob('*.jsonl*'):
        found = re.fullmatch(r'(.+)\.jsonl(?:\.(\d+))?', path.name)
        if found:  # the part without a number is the newest
            logs.setdefault('/' + printable(found[1]).replace('.', '/'), []).append((int(found[2] or 0) or float('inf'), path))
    for topic, parts in sorted(logs.items()):
        count, previous, times, order = {}, None, [], Order()

        def bad(text):
            nonlocal problems
            problems += 1
            say(f'PROBLEM  {printable(path.name)}, line {number}: {text}')
        for _, path in sorted(parts):
            with path.open(encoding='utf-8', errors='replace') as lines:
                for number, line in enumerate(lines, 1):
                    line = line.rstrip('\n')
                    try:
                        entry = parse(line)
                        if entry['previous'] != previous and previous is not None:
                            bad('something before this line was changed or removed')
                        source, key_id = (bytes.fromhex(entry[f]).decode() for f in ('source_id_hex', 'key_id_hex'))
                        if (source, key_id) not in keys:
                            raise ValueError(f'no key {key_id} of {source} is known')
                        if topic_of(entry) != topic:
                            raise ValueError('it belongs to another topic')
                        commands = check_line(line, keys[source, key_id])
                        order.check(line, commands)
                    except Exception as exc:  # the nodes' user can write anything here
                        bad(f'not evidence: {exc!r}')
                    else:
                        times.append(entry['time'])
                        count[source] = count.get(source, 0) + len(commands)
                        if show:
                            stamp = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(entry['time']))
                            for counter, payload in commands:
                                text = ' '.join(f'{v:g}' for v in struct.unpack('<6d', payload)) if len(payload) == 48 else payload.hex()
                                say(f'{stamp}  {topic}  {source}  {counter}  {text}')
                    previous = hashlib.sha256(line.encode()).hexdigest()
        if times:
            first, last = (time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t)) for t in (min(times), max(times)))
            say(f'{topic}: ' + ', '.join(f'{n} commands signed by {source}' for source, n in sorted(count.items())) +
                f' ({first} to {last})')
        elif not problems:
            say(f'{topic}: no commands yet')
    if not logs:
        say('no evidence yet: this host has not accepted any signed command')
    say(f'{problems} problem(s) found' if problems else 'all signatures are valid' if logs else '')
    return problems
