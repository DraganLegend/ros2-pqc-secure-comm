"""Checks a receiver's audit log with nothing but the sender's public key, as a third party would.

    python3 -m ros2_pqc_fast.evidence audit.jsonl identity-1.pub
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path
from typing import Iterator, List, Tuple

from ros2_pqc_fast._native import verify_audit, verify_one_time_keys

N = 24
HEADER = 32  # bytes; where the payload starts is part of what was signed
DATA = 5
ALGORITHMS = b'ros2-pqc-fast v3 X25519+ML-KEM-768 ML-DSA-44 LM-OTS-SHA256/192 AES-256-GCM'
CHAINS = {2: (101, 6), 4: (51, 4)}  # w: (chains, checksum shift)


def recover(w: int, identifier: bytes, q: int, message: bytes, signature: bytes) -> bytes:
    """LM-OTS public key candidate, RFC 8554 algorithm 4b with SHA-256/192."""
    chains, shift = CHAINS[w]
    if len(signature) != N * (chains + 1):
        raise ValueError('wrong signature length')
    prefix = identifier + struct.pack('>I', q)
    digest = hashlib.sha256(prefix + b'\x81\x81' + signature[:N] + message).digest()[:N]
    top = (1 << w) - 1

    def digits(data: bytes) -> List[int]:
        return [byte >> (8 - w * (i + 1)) & top for byte in data for i in range(8 // w)]
    checksum = sum(top - digit for digit in digits(digest)) << shift
    ends = b''
    for chain, digit in enumerate(digits(digest + struct.pack('>H', checksum))[:chains]):
        node = signature[N * (chain + 1):N * (chain + 2)]
        for step in range(digit, top):
            node = hashlib.sha256(prefix + struct.pack('>HB', chain, step) + node).digest()[:N]
        ends += node
    return hashlib.sha256(prefix + b'\x80\x80' + ends).digest()[:N]


def parse(line: str) -> dict:
    def once(pairs):
        if len({name for name, _ in pairs}) != len(pairs):
            raise ValueError('a field is repeated')
        return dict(pairs)
    return json.loads(line, object_pairs_hook=once)


def topic_of(entry: dict) -> str:
    """The topic that the sender signed. Raises ValueError if the line names another one."""
    names = [bytes.fromhex(entry[f]) for f in ('scope_hex', 'topic_hex', 'type_hex')]
    signed = hashlib.sha256(b''.join(struct.pack('<I', len(name)) + name for name in (ALGORITHMS, *names))).hexdigest()
    if signed != entry['context']:
        raise ValueError('the commands were signed for another topic')
    return names[1].decode()


class Order:
    """Finds commands that are listed twice."""

    def __init__(self):
        self.last = {}

    def check(self, line: str, commands: List[Tuple[int, bytes]]) -> None:
        session = parse(line)['transcript'].lower()
        for counter, _ in commands:
            if counter <= self.last.get(session, 0):
                raise ValueError(f'command {counter} is listed twice or in the wrong order')
            self.last[session] = counter


def check_line(line: str, public_key: bytes) -> List[Tuple[int, bytes]]:
    """(counter, payload) of every command in one line. Raises ValueError unless the sender signed all of them."""
    entry = parse(line)
    context, transcript = bytes.fromhex(entry['context']), bytes.fromhex(entry['transcript'])
    signature, first = bytes.fromhex(entry['signature']), entry['first']
    one_time = 'one_time_keys' in entry
    proofs = bytes.fromhex(entry['one_time_keys' if one_time else 'leaves'])
    size = N if one_time else 32
    message = context + transcript + (bytes([entry['w']]) if one_time else b'') + struct.pack('<Q', first) + proofs
    if not (verify_one_time_keys if one_time else verify_audit)(public_key, message, signature):
        raise ValueError('batch signature is wrong')
    identifier = hashlib.sha256(b'ros2-pqc-fast one-time id\0' + transcript).digest()[:16]
    commands = []
    for record in entry['records']:
        header, payload = bytes.fromhex(record['header']), bytes.fromhex(record['payload'])
        if len(header) != HEADER or header[0] != DATA:
            raise ValueError('not the header of a command')
        counter, = struct.unpack_from('<Q', header, 12)
        index = counter - first
        if not 0 <= index < len(proofs) // size:
            raise ValueError(f'command {counter} is outside its batch')
        if one_time:
            proof = recover(entry['w'], identifier, counter, header + payload, bytes.fromhex(record['one_time_signature']))
        else:
            proof = hashlib.sha256(header + payload).digest()
        if proof != proofs[index * size:(index + 1) * size]:
            raise ValueError(f'command {counter} was not signed')
        commands.append((counter, payload))
    return commands


def check_log(text: str, public_key: bytes) -> Iterator[Tuple[int, bytes]]:
    previous, order = '00' * 32, Order()
    for number, line in enumerate(text.splitlines(), 1):
        entry = parse(line)
        if 'topic_hex' in entry:  # not in the lines of older versions
            topic_of(entry)
        if entry['previous'] != previous:
            raise ValueError(f'line {number}: a line before this one was changed or removed')
        previous = hashlib.sha256(line.encode()).hexdigest()
        commands = check_line(line, public_key)
        order.check(line, commands)
        yield from commands


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('log', type=Path)
    parser.add_argument('public_key', type=Path, help='of the only sender in this log')
    args = parser.parse_args()
    count = sum(1 for _ in check_log(args.log.read_text(), args.public_key.read_bytes()))
    print(f'{count} commands, all signed by the holder of {args.public_key}')


if __name__ == '__main__':
    main()
