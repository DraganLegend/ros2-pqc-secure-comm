"""One attack per check of spec.py. `World` plays gate, agent, approver, authority and witness."""
import base64
import json

import pytest

import spec
from spec import Audit, Key, KeyList, Log, Refused, Witness, compact, digest, sign, strict, verify

LEVELS = {'gate': 2, 'agent': 2, 'witness': 2, 'approver': 0}
STRONG = {'gate': 3, 'agent': 3, 'witness': 3, 'approver': 3}
MOVE = {'name': '/navigate_to_pose', 'type': 'nav2_msgs/action/NavigateToPose', 'frame': 'map', 'x': 4.2, 'y': 1.5, 'yaw': 0.0}


class World:
    def __init__(self, suite=1, approver_suite=16):
        self.authority = Key('authority', 3)
        self.gate, self.agent, self.witness_key = (Key(role, suite) for role in ('gate', 'agent', 'witness'))
        self.approver = Key('approver', approver_suite)
        self.records = [key.record() for key in (self.gate, self.agent, self.witness_key, self.approver)]
        self.log, self.witness, self.n, self.move = Log(self.gate), Witness(self.witness_key), 0, MOVE
        self.use(KeyList.issue(self.authority, 1, self.records, LEVELS))
        self.boot()

    def use(self, keylist):
        self.keylist = keylist
        self.keys = KeyList.accept(self.authority.record(), keylist, getattr(self, 'keys', None))

    def boot(self):
        self.log.boot(self.keylist)
        self.session = self.log.epoch[:16]
        self.log.add('session', session=self.session, agent=self.agent.kid)

    def request(self, **changes):
        self.n += 1
        payload = compact({'v': 1, 'session': self.session, 'n': self.n, 'tool': 'navigate',
                           'args': {'x': 4.2, 'y': 1.5, 'yaw': 0.0}, 'why': 'bring the box to the door', **changes})
        self.log.add('request', signed=sign(self.agent, 'agent', 'request', payload.encode()))
        return digest(payload)

    def ticket(self, request, **changes):
        ticket = compact({'ticket': f'{self.n:032x}', 'epoch': self.log.epoch, 'request': request, 'robot': 'r1',
                          'agent': self.agent.kid, 'class': 'approve', 'action': self.move,
                          'text': 'Drive to x 4.2 m, y 1.5 m on map "hall"', 'why': 'bring the box to the door',
                          'limits': {'speed': 0.3, 'seconds': 60},
                          'preconditions': {'pose': [0.0, 0.0, 0.0], 'map': 'hall', 'mode': 'auto', 'zone': 'a'},
                          'policy': digest('policy'), 'expires_in_ms': 120_000, **changes})
        self.log.add('ticket', ticket=ticket)
        return digest(ticket)

    def approval(self, ticket, decision='approve', key=None):
        key = key or self.approver
        signed = sign(key, 'approver', 'approval', compact({'decision': decision, 'digest': ticket}).encode())
        self.log.add('approval', signed=signed)
        return signed

    def decide(self, request, ticket=None, cls='approve', decision='allow'):
        self.log.add('decision', request=request, ticket=ticket, action=self.move, decision=decision, **{'class': cls})

    def start(self, request, action=None):
        self.log.add('start', request=request, action=action or self.move)

    def finish(self, request):
        self.log.t += 9000
        self.log.add('result', request=request, status='succeeded')

    def action(self):
        """The normal way: request, ticket, approval, decision, start, result."""
        request = self.request()
        ticket = self.ticket(request)
        self.log.t += 4000
        self.approval(ticket)
        self.decide(request, ticket)
        self.start(request)
        self.finish(request)
        return request, ticket

    def countersign(self):
        self.log.checkpoint()
        return self.witness.countersign(self.keys, self.log.lines[self.witness.count:], '2026-12-25T06:00:00Z')

    def codes(self, checkpoint='make', text=None, known_version=1):
        checkpoint = self.countersign() if checkpoint == 'make' else checkpoint
        audit = Audit(self.log.text() if text is None else text, self.authority.record(), checkpoint, known_version)
        return {code for _, code, _ in audit.problems}


@pytest.fixture
def world():
    return World()


def refused(code, *args):
    with pytest.raises(Refused) as caught:
        verify(*args)
    assert caught.value.code == code


def change(envelope, **fields):
    return compact({**json.loads(envelope), **fields})


# ------------------------------------------------------------ signatures
@pytest.mark.parametrize('suite', spec.SUITES)
def test_every_suite_signs_and_verifies(suite):
    """The honest case, also with a payload that is not ASCII."""
    key = Key('approver', suite)
    keys = KeyList(1, LEVELS, [key.record()])
    assert verify(keys, sign(key, 'approver', 'approval', '前進'.encode()), 'approver', 'approval') == '前進'


@pytest.mark.parametrize('suite', spec.SUITES)
def test_changed_payload(suite):
    """One other character in the payload."""
    key = Key('approver', suite)
    refused('signature', KeyList(1, LEVELS, [key.record()]), change(sign(key, 'approver', 'approval', b'x=1'), payload='x=2'),
            'approver', 'approval')


@pytest.mark.parametrize('suite', [1, 2])
@pytest.mark.parametrize('part', [0, 1])
def test_one_half_of_a_hybrid_is_not_enough(world, suite, part):
    """An attacker who broke one of the two algorithms: the other half is from another key, missing, or doubled."""
    key, other = Key('agent', suite), Key('agent', suite)
    keys = KeyList(1, LEVELS, [key.record()])
    good = json.loads(sign(key, 'agent', 'request', b'{}'))['sig']
    signed = spec.message(key.suite, key.kid, 'agent', 'request', b'{}')
    forged = base64.b64encode(other.parts[part].sign(signed)).decode()
    envelope = sign(key, 'agent', 'request', b'{}')
    refused('signature', keys, change(envelope, sig=[forged if i == part else good[i] for i in (0, 1)]), 'agent', 'request')
    refused('signature', keys, change(envelope, sig=[good[1 - part]]), 'agent', 'request')
    refused('signature', keys, change(envelope, sig=[good[1 - part]] * 2), 'agent', 'request')


def test_envelope_cannot_choose_its_suite(world):
    """The envelope names another suite than the key list: refused before any signature is looked at."""
    for suite in (2, 3, 16, 99):
        refused('suite', world.keys, change(sign(world.agent, 'agent', 'request', b'{}'), suite=suite), 'agent', 'request')


def test_suite_id_is_signed():
    """Same key material registered under another suite id (a wrong or old key list): the signature does not carry over."""
    key = Key('approver', 1)
    signed = sign(key, 'approver', 'approval', b'{}')
    assert spec.message(1, key.kid, 'approver', 'approval', b'{}') != spec.message(2, key.kid, 'approver', 'approval', b'{}')
    record = {**key.record(), 'suite': 4}
    spec.SUITES[4] = spec.SUITES[1]
    try:
        refused('signature', KeyList(1, LEVELS, [record]), change(signed, suite=4), 'approver', 'approval')
    finally:
        del spec.SUITES[4]


def test_agent_key_as_approver(world):
    """The agent signs its own approval, once as `approver` and once as what it is."""
    for claimed in ('approver', 'agent'):
        refused('role', world.keys, sign(world.agent, claimed, 'approval', b'{}'), 'approver', 'approval')


def test_role_is_signed(world):
    """Key list with a changed role: an old signature of the same key does not become an approval."""
    record = {**world.agent.record(), 'role': 'approver'}
    refused('signature', KeyList(1, LEVELS, [record]), change(sign(world.agent, 'agent', 'approval', b'{}'), role='approver'),
            'approver', 'approval')


def test_signature_moved_to_another_kind(world):
    """A signed `request` handed in as something else, with and without changing the word in the envelope."""
    envelope = sign(world.agent, 'agent', 'request', b'{}')
    refused('kind', world.keys, envelope, 'agent', 'stop')
    refused('signature', world.keys, change(envelope, kind='stop'), 'agent', 'stop')


def test_key_id_is_signed(world):
    """The key id in the envelope is part of the signed bytes, so a record cannot be renamed."""
    renamed = {**world.agent.record(), 'kid': 'a' * 32}
    refused('signature', KeyList(1, LEVELS, [renamed]), change(sign(world.agent, 'agent', 'request', b'{}'), kid='a' * 32),
            'agent', 'request')


def test_lengths_are_signed():
    """Moving a character from one field to the next gives other bytes."""
    assert spec.message(1, 'ab', 'c', 'd', b'e') != spec.message(1, 'a', 'bc', 'd', b'e')
    assert spec.message(1, 'a', 'b', 'c', b'de') != spec.message(1, 'a', 'b', 'cd', b'e')
    assert spec.message(1, 'a', 'b', 'c', b'').startswith(b'ros2-agent-gate signature v1\0')


def test_unknown_key(world):
    """A key that the list does not contain."""
    refused('unknown-key', world.keys, sign(Key('agent', 1), 'agent', 'request', b'{}'), 'agent', 'request')


@pytest.mark.parametrize('text', ['', '[]', '{"suite":1}', '{"a":1,"a":2}', '{"a":NaN}', '[' * 100_000])
def test_malformed_envelope(world, text):
    """Garbage is refused, never an exception of another sort."""
    refused('format', world.keys, text, 'agent', 'request')


@pytest.mark.parametrize('text', ['{"x":NaN}', '{"x":[-Infinity]}', '{"x":{"y":1,"y":2}}'])
def test_strict_json(text):
    """Values and duplicates that parsers disagree about, also deep inside."""
    with pytest.raises(Refused):
        strict(text)


def test_duplicate_name_in_an_envelope(world):
    """Two parsers could read two different kinds out of the same line."""
    envelope = sign(world.agent, 'agent', 'request', b'{}')
    refused('format', world.keys, envelope[:-1] + ',"kind":"request"}', 'agent', 'request')


def test_payload_that_is_not_text(world):
    """A lone surrogate cannot be turned into bytes."""
    envelope = sign(world.agent, 'agent', 'request', b'{}').replace('"payload":"{}"', '"payload":"\\ud800"')
    refused('signature', world.keys, envelope, 'agent', 'request')


def test_fido2_without_a_person():
    """Key not touched, or no PIN or fingerprint: the signature is right and still refused."""
    key = Key('approver', 16)
    for flags in (0, 1, 4):
        key.parts[0].flags = flags
        refused('fido2-user', KeyList(1, LEVELS, [key.record()]), sign(key, 'approver', 'approval', b'{}'), 'approver', 'approval')


def test_fido2_from_another_site():
    """A phishing page of another origin got the person to touch the key."""
    key = Key('approver', 16)
    key.parts[0].ORIGIN = 'https://agent-gate.evil'
    refused('fido2-site', KeyList(1, LEVELS, [key.record()]), sign(key, 'approver', 'approval', b'{}'), 'approver', 'approval')


# ------------------------------------------------------------ key list
def test_validity_in_versions():
    """A key counts from `first` until before `end`."""
    key = Key('agent', 1)
    envelope = sign(key, 'agent', 'request', b'{}')
    for version, good in ((1, False), (2, True), (3, True), (4, False)):
        keys = KeyList(version, LEVELS, [key.record(2, 4)])
        if good:
            assert verify(keys, envelope, 'agent', 'request') == '{}'
        else:
            refused('key-version', keys, envelope, 'agent', 'request')


def test_minimum_suite(world):
    """A key of a suite below the minimum of its role: a FIDO2 approver is allowed, a FIDO2 agent is not."""
    key = Key('agent', 16)
    refused('minimum', KeyList(1, LEVELS, [key.record()]), sign(key, 'agent', 'request', b'{}'), 'agent', 'request')
    refused('minimum', KeyList(1, STRONG, [world.approver.record()]), sign(world.approver, 'approver', 'approval', b'{}'),
            'approver', 'approval')


def accept(code, world, text):
    with pytest.raises(Refused) as caught:
        KeyList.accept(world.authority.record(), text, world.keys)
    assert caught.value.code == code


def test_keylist_rollback(world):
    """An older list, or another list with the same number, after a newer one."""
    first = world.keylist
    world.use(KeyList.issue(world.authority, 2, world.records, LEVELS))
    accept('rollback', world, first)
    accept('rollback', world, KeyList.issue(world.authority, 2, world.records[:3], LEVELS))
    world.log.add('policy', keylist=world.keylist)
    world.log.boot(first)
    assert world.codes(world.countersign()) == {'rollback', 'epoch'}


def test_keylist_of_somebody_else(world):
    """Signed by another authority, or by the gate."""
    accept('unknown-key', world, KeyList.issue(Key('authority', 3), 2, world.records, LEVELS))
    accept('unknown-key', world, sign(world.gate, 'authority', 'keylist', b'{}'))


def test_one_key_in_two_roles(world):
    """The authority lists the agent's key also as approver, or its Ed25519 half in a second hybrid."""
    agent = world.agent.record()
    accept('keylist', world, KeyList.issue(world.authority, 2, [agent, {**agent, 'role': 'approver'}], LEVELS))
    mixed = Key('approver', 1)
    mixed.publics[1] = world.agent.publics[1]
    mixed.kid = spec.key_id(1, mixed.publics)
    accept('keylist', world, KeyList.issue(world.authority, 2, [agent, mixed.record()], LEVELS))


def test_key_id_belongs_to_the_key(world):
    """A record whose id is not made from its key."""
    accept('keylist', world, KeyList.issue(world.authority, 2, [{**world.agent.record(), 'kid': 'a' * 32}], LEVELS))


# ------------------------------------------------------------ log: honest cases
@pytest.mark.parametrize('approver_suite', [1, 16])
def test_honest_log(approver_suite):
    """Approved, bounded and denied actions, a stop, a restart with the same key list: nothing to report."""
    world = World(approver_suite=approver_suite)
    world.action()
    request = world.request()
    world.decide(request, cls='bounded')
    world.start(request)
    world.log.add('stop', by='agent')
    world.finish(request)
    request = world.request()
    ticket = world.ticket(request)
    world.approval(ticket, 'deny')
    world.decide(request, ticket, decision='refuse')
    world.boot()
    world.n = 0
    world.action()
    assert world.codes() == set()


# ------------------------------------------------------------ log: attacks on the chain
def test_line_removed_moved_or_changed(world):
    """Cut out, reordered, or replaced by another line that the gate really signed."""
    world.action()
    point, lines = world.countersign(), world.log.lines
    for forged in (lines[:4] + lines[5:], lines[:4] + [lines[5], lines[4]] + lines[6:], lines[:4] + [lines[3]] + lines[5:]):
        assert 'chain' in world.codes(point, ''.join(line + '\n' for line in forged))


def test_missing_tail(world):
    """The last lines are cut off; what is left is a perfect chain, only the witness knows better."""
    world.action()
    point = world.countersign()
    for keep in (len(world.log.lines) - 1, 3):
        assert world.codes(point, ''.join(line + '\n' for line in world.log.lines[:keep])) == {'tail'}


def test_log_without_checkpoint(world):
    """Nobody but the gate says where the log ends."""
    assert world.codes(None) == {'no-checkpoint'}


def test_torn_last_line(world):
    """Power cut in the middle of a write."""
    assert 'torn' in world.codes(text=world.log.text() + world.log.lines[-1][:100])


def test_checkpoint_by_the_gate_alone(world):
    """The gate plays its own witness."""
    world.log.checkpoint()
    payload = compact({'count': len(world.log.lines), 'head': digest(world.log.lines[-1]), 'time': ''}).encode()
    assert world.codes(sign(world.gate, 'witness', 'checkpoint', payload)) == {'role'}


def test_wrong_count_in_a_checkpoint_line(world):
    """The gate's own checkpoint line does not fit its place."""
    world.log.add('checkpoint', count=7, head=digest(world.log.lines[-1]))
    assert world.codes() == {'checkpoint'}


def test_lines_after_the_checkpoint_are_marked(world):
    """The verifier says how far the witness has seen."""
    point = world.countersign()
    seen = len(world.log.lines)
    world.action()
    audit = Audit(world.log.text(), world.authority.record(), point)
    assert audit.problems == [] and audit.witnessed == seen < len(world.log.lines)


def test_witness_refuses_a_second_history(world):
    """The gate rewrites lines that the witness has already signed, or shows it a gap."""
    world.countersign()
    world.action()
    world.log.checkpoint()
    for lines in (world.log.lines, world.log.lines[world.witness.count + 1:]):
        with pytest.raises(Refused) as caught:
            world.witness.countersign(world.keys, lines, '')
        assert caught.value.code == 'fork'


def test_witness_wants_a_checkpoint_line(world):
    """The witness signs only where the gate itself made a checkpoint."""
    with pytest.raises(Refused) as caught:
        world.witness.countersign(world.keys, world.log.lines, '')
    assert caught.value.code == 'kind'


# ------------------------------------------------------------ log: attacks on the meaning
def test_start_without_decision(world):
    """Started although nothing was decided, or although it was refused, or decided before a restart."""
    request = world.request()
    world.start(request)
    assert world.codes() == {'start-without-decision'}
    for cls, decision in (('approve', 'refuse'), ('bounded', 'refuse'), ('bounded', 'allow')):
        world = World()
        request = world.request()
        world.decide(request, cls=cls, decision=decision)
        if decision == 'allow':
            world.boot()
        world.start(request)
        assert world.codes() == {'start-without-decision'}


def test_decision_without_request(world):
    """The gate acts although the agent signed nothing."""
    world.decide('0' * 64, cls='bounded')
    assert world.codes() == {'decision-without-request'}


@pytest.mark.parametrize('cls', ['approve', 'supervised'])
def test_start_without_approval(cls):
    """No answer, or the answer was no, also when a yes follows."""
    for answers in ((), ('deny',), ('deny', 'approve')):
        world = World()
        request = world.request()
        ticket = world.ticket(request)
        for answer in answers:
            world.approval(ticket, answer)
        world.decide(request, ticket, cls)
        world.start(request)
        assert world.codes() == {'start-without-approval'}


def test_approval_of_other_bytes(world):
    """The digest belongs to a ticket that differs in one number from the logged one."""
    request = world.request()
    ticket = world.ticket(request)
    shown = strict(strict(world.log.lines[-1])['payload'])['ticket'].replace('"x":4.2', '"x":4.3')
    world.approval(digest(shown))
    world.decide(request, ticket)
    world.start(request)
    assert world.codes() == {'approval-digest', 'start-without-approval'}


def test_approval_used_twice(world):
    """The second start rests on the first approval, once for a new request and once for the same request."""
    request, ticket = world.action()
    second = world.request()
    world.decide(second, ticket)
    world.start(second)
    assert world.codes() == {'approval-reused', 'approval-other-action'}
    world = World()
    request, ticket = world.action()
    world.start(request)
    assert {'approval-reused', 'started-twice'} <= world.codes()


def test_second_signature_does_not_give_a_second_start(world):
    """The person clicks twice: two valid signatures, one ticket, one start."""
    request, ticket = world.action()
    world.approval(ticket)
    world.decide(request, ticket)
    world.start(request)
    assert {'approval-reused', 'started-twice'} <= world.codes()


def test_bounded_action_started_twice(world):
    """One decision, one start."""
    request = world.request()
    world.decide(request, cls='bounded')
    world.start(request)
    world.start(request)
    assert world.codes() == {'started-twice'}


def test_ticket_from_another_epoch(world):
    """The gate restarts between question and answer, or between answer and start."""
    request = world.request()
    ticket = world.ticket(request)
    world.boot()
    world.approval(ticket)
    assert world.codes() == {'ticket-epoch'}
    world = World()
    request = world.request()
    ticket = world.ticket(request)
    world.approval(ticket)
    world.boot()
    world.decide(request, ticket)
    world.start(request)
    assert world.codes() == {'ticket-epoch', 'decision-without-request'}


@pytest.mark.parametrize('before, after, good', [
    (119_000, 900, True), (4000, 10_000, True), (4000, 10_001, False), (119_000, 1001, False), (120_001, 0, False)])
def test_expiry_by_the_gates_clock(world, before, after, good):
    """Ticket 120 s, start within 10 s after the answer and never after the end of the ticket."""
    request = world.request()
    ticket = world.ticket(request)
    world.log.t += before
    world.approval(ticket)
    world.decide(request, ticket)
    world.log.t += after
    world.start(request)
    assert world.codes() == (set() if good else {'expired'})


def test_ticket_written_again(world):
    """The same ticket a second time, to start its 120 seconds anew."""
    request = world.request()
    ticket = world.ticket(request)
    line = strict(strict(world.log.lines[-1])['payload'])
    world.log.t += 100_000
    world.log.add('ticket', ticket=line['ticket'])
    world.log.t += 30_000
    world.approval(ticket)
    assert world.codes() == {'replay', 'expired'}


def test_late_answer_alone(world):
    """An answer after the end of the ticket is reported even when nothing starts."""
    ticket = world.ticket(world.request())
    world.log.t += 120_001
    world.approval(ticket)
    assert world.codes() == {'expired'}


def test_clock_and_epoch(world):
    """The clock runs backwards to rescue a ticket; the epoch changes without a boot; an old epoch comes back."""
    world.log.t = 5000
    world.log.add('session')
    world.log.t = 4000
    world.log.add('session')
    assert world.codes() == {'clock'}
    world = World()
    old, world.log.epoch = world.log.epoch, 'other'
    world.log.add('session')
    world.log.epoch = old
    assert world.codes() == {'epoch'}
    world = World()
    world.log.add('boot', keylist=world.keylist)
    assert world.codes() == {'epoch'}


def test_started_something_else(world):
    """Decided and approved x = 4.2, started x = 9."""
    request = world.request()
    world.decide(request, cls='bounded')
    world.start(request, {**MOVE, 'x': 9})
    assert world.codes() == {'action'}


def test_approved_something_else(world):
    """Decision and start agree with each other but not with what the person saw."""
    request = world.request()
    ticket = world.ticket(request, action={**MOVE, 'x': 0.1})
    world.approval(ticket)
    world.decide(request, ticket)
    world.start(request)
    assert world.codes() == {'approval-other-action'}


def test_replayed_request(world):
    """The same signed request a second time."""
    world.request()
    world.log.add('request', signed=strict(strict(world.log.lines[-1])['payload'])['signed'])
    assert world.codes() == {'replay'}


def test_agent_approves_itself_in_the_log(world):
    """The agent's signature inside an `approval` line."""
    request = world.request()
    ticket = world.ticket(request)
    world.approval(ticket, key=world.agent)
    world.decide(request, ticket)
    world.start(request)
    assert world.codes() == {'role', 'start-without-approval'}


@pytest.mark.parametrize('who', ['agent', 'approver'])
def test_revoked_key(who):
    """Used after the revocation, or revoked between signature and start; a new key list does not bring the key back."""
    world = World()
    world.log.add('revoke', kid=getattr(world, who).kid)
    world.approval(world.ticket(world.request()))
    assert 'revoked' in world.codes()
    world = World()
    request = world.request()
    ticket = world.ticket(request)
    world.approval(ticket)
    world.decide(request, ticket)
    world.log.add('revoke', kid=getattr(world, who).kid)
    world.start(request)
    assert world.codes() == {'revoked'}
    world = World()
    world.log.add('revoke', kid=getattr(world, who).kid)
    world.use(KeyList.issue(world.authority, 2, world.records, LEVELS))
    world.log.add('policy', keylist=world.keylist)
    world.approval(world.ticket(world.request()))
    assert 'revoked' in world.codes()


def test_line_signed_by_somebody_else(world):
    """A line that the agent appended itself, and a log that starts without a key list."""
    world.log.key = world.agent
    world.log.add('stop')
    world.log.key = world.gate
    assert world.codes() == {'role'}
    world.log.lines = []
    world.log.add('stop')
    assert 'no-keylist' in world.codes(None)


def test_unknown_kind(world):
    """A kind that the contract does not have."""
    world.log.add('note')
    assert world.codes() == {'format'}


# ------------------------------------------------------------ change of the algorithm
class Migration:
    """Key list 1: only suite 2. Key list 2: both, everybody changes over. Key list 3: only suite 1."""

    def __init__(self):
        world = self.world = World(suite=2, approver_suite=2)
        self.old = [world.gate, world.agent, world.witness_key, world.approver]
        world.action()
        self.old_point, self.v1_lines = world.countersign(), len(world.log.lines)
        new = [Key(key.role, 1) for key in self.old]
        both = [key.record() for key in self.old] + [key.record(2) for key in new]
        world.use(KeyList.issue(world.authority, 2, both, LEVELS))
        world.log.key, world.agent, world.witness.key, world.approver = new
        world.log.add('policy', keylist=world.keylist)
        self.anchor = world.countersign()  # re-anchoring: new suite over the head of the old log, before the old one ends
        closed = [key.record(1, 3) for key in self.old] + [key.record(2) for key in new]
        world.use(KeyList.issue(world.authority, 3, closed, STRONG))
        world.log.add('policy', keylist=world.keylist)
        world.action()

    def forged(self):
        """Suite 2 is broken: the attacker has all old private keys and writes a new past, in which the robot was sent to
        x = 9.9. Each signature is valid, and boot line, epoch and session are the real ones."""
        fake = World.__new__(World)
        fake.__dict__.update(self.world.__dict__)
        fake.log, fake.n, fake.move = Log(self.old[0]), 0, {**MOVE, 'x': 9.9}
        fake.agent, fake.approver = self.old[1], self.old[3]
        fake.log.lines, fake.log.epoch = self.world.log.lines[:2], self.world.log.epoch
        fake.action()
        fake.log.checkpoint()
        assert len(fake.log.lines) == self.v1_lines
        return fake.log.lines


@pytest.fixture(scope='module')
def migration():
    return Migration()


def test_migration_is_clean(migration):
    """One log over all three key lists, with the anchor made during key list 2 and with a newer one."""
    world = migration.world
    text = world.log.text()
    assert world.codes(migration.anchor, text, known_version=3) == set()
    assert world.codes(text=None, known_version=3) == set()


@pytest.mark.parametrize('who', [0, 1, 3])
def test_old_keys_end_with_key_list_3(migration, who):
    """After the change nobody can sign with the old suite."""
    key = migration.old[who]
    refused('key-version', migration.world.keys, sign(key, key.role, 'request', b'{}'), key.role, 'request')


def test_forged_old_log_is_not_the_anchored_one(migration):
    """Without the anchor the forgery is perfect. With it the head differs, alone or followed by the real new lines."""
    world, fake = migration.world, migration.forged()
    fake_text = ''.join(line + '\n' for line in fake)
    assert world.codes(None, fake_text) == {'no-checkpoint'}  # every signature and every link in it is valid
    rest = ''.join(line + '\n' for line in world.log.lines[len(fake):])
    assert world.codes(migration.anchor, fake_text + rest, known_version=3) == {'chain'}
    padded = Log(migration.old[0])
    padded.__dict__.update(lines=list(fake), epoch=strict(strict(fake[-1])['payload'])['epoch'], t=10**6)
    keylists = [strict(strict(line)['payload']).get('keylist') for line in world.log.lines]
    padded.add('policy', keylist=next(text for text in keylists[1:] if text))
    padded.checkpoint()
    assert world.codes(migration.anchor, padded.text()) == {'anchor'}


def test_forged_old_checkpoint(migration):
    """The attacker also has the old witness key. Only a verifier who knows that key list 3 exists refuses this."""
    world, fake = migration.world, migration.forged()
    payload = compact({'count': len(fake), 'head': digest(fake[-1]), 'time': ''}).encode()
    point, text = sign(migration.old[2], 'witness', 'checkpoint', payload), ''.join(line + '\n' for line in fake)
    assert world.codes(point, text, known_version=1) == set()  # the limit of an offline verifier
    assert world.codes(point, text, known_version=3) == {'old-keylist'}


def test_old_checkpoint_after_the_change(migration):
    """A checkpoint of the old suite proves nothing any more, so the re-anchoring must happen before key list 3."""
    assert migration.world.codes(migration.old_point, known_version=3) == {'key-version'}
