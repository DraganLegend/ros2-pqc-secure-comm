"""Admits a host with a one-time code, and hands out bundles and renewals.

The code is a random 80-bit secret that a person carries from the authority to the new host. Both messages are
authenticated with it, so neither side needs to know the other's keys before. Nothing secret is sent, so finding
the code after it has expired gives an attacker nothing. The rest is protected by the signatures inside.

A bundle lists names, addresses and command topics, so only members get it: they sign a fresh nonce of the server.
The answers are not encrypted. Whoever can read the network between a member and the authority can read them.
"""
import base64
import collections
import hashlib
import hmac
import itertools
import json
import queue
import secrets
import socket
import threading
import time

from .common import Problem, printable, signer_id, unseal

PORT = 47799
LIMIT = 4_000_000
NONCE_SECONDS = 30
CONNECTIONS, PER_ADDRESS = 32, 4  # at the same time


def new_code() -> str:
    text = base64.b32encode(secrets.token_bytes(10)).decode()
    return '-'.join(text[i:i + 4] for i in range(0, 16, 4))


def mac(code: str, label: str, *parts: str) -> str:
    secret = hashlib.sha256(b'ros2-pqc pairing\0' + code.replace('-', '').upper().encode()).digest()
    return hmac.new(secret, json.dumps([label, *parts]).encode(), 'sha256').hexdigest()


def new_nonce(secret: bytes) -> str:
    """Carries its own proof, so the server keeps no state for hosts that only ask."""
    made = str(time.monotonic_ns())
    return f"{made}.{hmac.new(secret, made.encode(), 'sha256').hexdigest()}"


def check_nonce(secret: bytes, nonce: str):
    made, _, proof = nonce.partition('.')
    if not hmac.compare_digest(proof.encode(), hmac.new(secret, made.encode(), 'sha256').hexdigest().encode()) or \
            time.monotonic_ns() - int(made) > NONCE_SECONDS * 1_000_000_000:
        raise Problem('the request is too old; try again')


def receive(connection, deadline: float) -> dict:
    data = b''
    while True:
        left = deadline - time.monotonic()
        if left <= 0 or len(data) > LIMIT:
            raise Problem('the other side is too slow or sent too much')
        connection.settimeout(left)
        chunk = connection.recv(65536)
        if not chunk:
            break
        data += chunk
    message = json.loads(data)
    if not isinstance(message, dict) or not all(isinstance(v, str) for v in message.values()):
        raise ValueError('unexpected message')
    return message


def ask(address: str, port: int, message: dict) -> dict:
    try:
        with socket.create_connection((address, port), timeout=10) as connection:
            connection.sendall(json.dumps(message).encode())
            connection.shutdown(socket.SHUT_WR)
            answer = receive(connection, time.monotonic() + 30)
    except (OSError, ValueError) as exc:
        raise Problem(f'cannot reach the authority at {address}:{port} ({exc}). '
                      'Is "pqc_fleet invite" or "pqc_fleet serve" running there, and the port open?') from None
    if 'error' in answer:
        raise Problem(f"the authority answered: {printable(answer['error'][:500])}")
    return answer


def join(host, address: str, port: int, code: str):
    request = host.request()
    answer = ask(address, port, {'op': 'join', 'request': request, 'mac': mac(code, 'request', request)})
    bundle = answer.get('bundle', '')
    if not hmac.compare_digest(answer.get('mac', ''), mac(code, 'bundle', request, bundle)):
        raise Problem('the answer does not prove knowledge of the code. Somebody may be interfering; nothing was changed.')
    host.info['fleet_key'] = signer_id(unseal('bundle', bundle)[1])
    host.info['authority'] = f'{address}:{port}'
    host.apply(bundle)


def fetch(host, address: str, port: int) -> str:
    request = host.update_request(ask(address, port, {'op': 'nonce'}).get('nonce', ''))
    answer = ask(address, port, {'op': 'bundle', 'request': request})
    blob = answer.get('bundle', '')
    host.check_proof(answer.get('proof', ''), request, blob)
    return blob


def serve(authority, listen: str, port: int, code: str = None, seconds: float = None, operator: bool = False,
          changed=lambda blob: None, say=print):
    """With a code, returns the name of the host that joined. Without, runs until interrupted."""
    end = time.monotonic() + seconds if seconds else None
    secret = secrets.token_bytes(32)
    one_at_a_time, joined, wrong = threading.Lock(), queue.SimpleQueue(), itertools.count(1)
    counting, busy = threading.Lock(), collections.Counter()

    def moves(name: str) -> str:
        topics = ', '.join(authority.state['members'][name]['commands'])
        return f'; operators send it the commands on {topics}' if topics else ''

    def reply(message: dict, peer: str):
        """The answer, and the name of the host if it joined."""
        nonlocal code
        operation = message.get('op')
        if operation == 'nonce':
            return {'nonce': new_nonce(secret)}, None
        if operation == 'bundle':
            check_nonce(secret, authority.member_nonce(message['request']))
            blob = authority.bundle()
            return {'bundle': blob, 'proof': authority.prove(message['request'], blob)}, None
        if operation == 'renew':
            blob = authority.renew(message['request'])
            changed(blob)
            name = unseal('request', unseal('renewal', message['request'])[0]['request'])[0]['name']
            say(f'{name} has new keys{moves(name)}')
            return {'bundle': blob}, None
        if operation == 'join' and code:
            request = message['request']
            # Guessing 80 random bits is hopeless, so wrong codes do not end the invitation. That would let anybody end it.
            if not hmac.compare_digest(message['mac'], mac(code, 'request', request)):
                if next(wrong) <= 10:
                    say(f'wrong code from {peer}')
                raise Problem('wrong code')
            blob = authority.admit(request, operator)
            answer = {'bundle': blob, 'mac': mac(code, 'bundle', request, blob)}
            code = None
            changed(blob)
            name = unseal('request', request)[0]['name']
            say(f'{name} is a member now{moves(name)}')
            return answer, name
        raise Problem('no invitation is open')

    def handle(connection, peer: str):
        name = None
        try:
            with connection:
                try:
                    message = receive(connection, time.monotonic() + 5)
                    with one_at_a_time:
                        answer, name = reply(message, peer)
                except Problem as exc:
                    answer = {'error': str(exc)}
                except Exception:  # whatever anybody sends, the others are still served
                    answer = {'error': 'request not understood'}
                try:
                    connection.settimeout(10)
                    connection.sendall(json.dumps(answer).encode())
                except OSError:
                    say(f'{peer} did not take the answer')
        finally:
            with counting:
                busy[peer] -= 1
            if name:
                joined.put(name)

    threads = []
    with socket.create_server((listen, port), reuse_port=False) as server:
        while joined.empty():
            if end and time.monotonic() > end:
                raise Problem('nobody joined in time; the code is not valid any more')
            server.settimeout(0.2 if code or seconds else None)
            try:
                connection, (peer, *_) = server.accept()
            except socket.timeout:
                continue
            with counting:
                full = busy[peer] >= PER_ADDRESS or sum(busy.values()) >= CONNECTIONS
                busy[peer] += not full
            if full:
                connection.close()
                continue
            threads = [thread for thread in threads if thread.is_alive()]
            threads.append(threading.Thread(target=handle, args=(connection, peer), daemon=True))
            threads[-1].start()
    end = time.monotonic() + 6  # another host may be waiting for its new keys
    for thread in threads:
        thread.join(max(0, end - time.monotonic()))
    return joined.get()
