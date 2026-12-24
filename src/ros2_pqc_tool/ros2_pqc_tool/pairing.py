"""Admits a host with a one-time code, and hands out bundles and renewals.

The code is a random 80-bit secret that a person carries from the authority to the new host. Both messages are
authenticated with it, so neither side needs to know the other's keys before. Nothing secret is sent, so finding
the code after it has expired gives an attacker nothing. The rest is protected by the signatures inside.

A bundle lists names, addresses and command topics, so only members get it: they sign a fresh nonce of the server.
The answers are not encrypted. Whoever can read the network between a member and the authority can read them.
"""
import base64
import hashlib
import hmac
import json
import secrets
import socket
import time

from .common import Problem, signer_id, unseal

PORT = 47799
LIMIT = 4_000_000
MAX_WRONG = 10
NONCE_SECONDS = 30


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
        raise Problem(f"the authority answered: {answer['error']}")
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
    nonce = ask(address, port, {'op': 'nonce'}).get('nonce', '')
    return ask(address, port, {'op': 'bundle', 'request': host.update_request(nonce)}).get('bundle', '')


def serve(authority, listen: str, port: int, code: str = None, seconds: float = None, operator: bool = False,
          changed=lambda blob: None, say=print):
    """With a code, returns the name of the host that joined. Without, runs until interrupted."""
    end = time.monotonic() + seconds if seconds else None
    wrong, secret = 0, secrets.token_bytes(32)
    with socket.create_server((listen, port), reuse_port=False) as server:
        while True:
            if end and time.monotonic() > end:
                raise Problem('nobody joined in time; the code is not valid any more')
            server.settimeout(max(0.1, end - time.monotonic()) if end else None)
            try:
                connection, peer = server.accept()
            except socket.timeout:
                continue
            joined = None
            with connection:
                try:
                    message = receive(connection, time.monotonic() + 5)
                    operation = message.get('op')
                    if operation == 'nonce':
                        answer = {'nonce': new_nonce(secret)}
                    elif operation == 'bundle':
                        check_nonce(secret, authority.member_nonce(message['request']))
                        answer = {'bundle': authority.bundle()}
                    elif operation == 'renew':
                        blob = authority.renew(message['request'])
                        changed(blob)
                        answer = {'bundle': blob}
                    elif operation == 'join' and code:
                        request = message['request']
                        if not hmac.compare_digest(message['mac'], mac(code, 'request', request)):
                            wrong += 1
                            say(f'wrong code from {peer[0]}')
                            if wrong >= MAX_WRONG:
                                raise SystemExit('too many wrong codes; the invitation is cancelled')
                            raise Problem('wrong code')
                        blob = authority.admit(request, operator)
                        changed(blob)
                        joined = unseal('request', request)[0]['name']
                        answer = {'bundle': blob, 'mac': mac(code, 'bundle', request, blob)}
                    else:
                        raise Problem('no invitation is open')
                except Problem as exc:
                    answer = {'error': str(exc)}
                except (OSError, ValueError, KeyError, TypeError):
                    answer = {'error': 'request not understood'}
                try:
                    connection.settimeout(10)
                    connection.sendall(json.dumps(answer).encode())
                except OSError:
                    say(f'{peer[0]} did not take the answer')
            if joined:
                return joined
