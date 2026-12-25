"""Protect a whole ROS 2 robot with one command. Nodes are not changed.

  first host    pqc_fleet secure --name robot_1
  another host  pqc_fleet invite                          (on the first host; prints a code)
                pqc_fleet join ADDRESS CODE --name robot_2
  any time      pqc_fleet check                           (what is not protected, and how to fix it)

Topics that move a robot can also get a post-quantum signature per message: add --command /cmd_vel to "secure" or
"join" on the robot, and --operator on the station that sends them.
"""
import argparse
import os
import pwd
import sys
import time
from pathlib import Path

from . import check, evidence, pairing
from .authority import OVERLAP, Authority
from .common import Files, Problem
from .host import EVIDENCE_MB, NETWORKS, Host


STANDARD = Path('/etc/ros2_pqc')


def authority_of(args) -> Authority:
    return Authority(args.dir / 'authority')


def finish(host: Host, args):
    line = host.profile()
    print(f"{host.info['name']} is protected (fleet version {host.info['version']}).")
    if host.network_mode() == 'off':
        print('DDS stays on this host. To talk to other hosts, bring up a VPN such as Tailscale or WireGuard on all of them and run\n'
              '  pqc_fleet network vpn --address <VPN address of this host>\n'
              'or accept DDS Security alone, which is not post-quantum:\n'
              '  pqc_fleet network classical --address <address of this host>')
    check.low_space(host, print)
    print(f'New login shells are protected. In this shell, and in services, run first:\n  {line}\n'
          'Restart nodes that are already running, then run "pqc_fleet check".')


def secure(args):
    host = Host.create(args.dir, args.name, args.operator, args.command, args.address, args.network, args.dds_only, args.evidence_mb)
    authority = Authority.create(args.dir / 'authority', args.fleet, args.domain, args.days)
    blob = authority.admit(host.request(), args.operator)
    host.info['fleet_key'] = authority.fingerprint()
    host.apply(blob)
    finish(host, args)
    print(f"The keys that admit other hosts are in {args.dir / 'authority'}. Back them up; for a fleet, prefer an operator "
          'station over a robot for this role.')


def invite(args):
    authority, host, code = authority_of(args), Host(args.dir), pairing.new_code()
    print(f'On the new host, within {args.minutes} minutes:\n  pqc_fleet join {args.address or host.info["address"] or "<address of this host>"} '
          f'{code} --name <name>{" --operator" if args.operator else ""}', flush=True)
    name = pairing.serve(authority, args.listen, args.port, code, args.minutes * 60, args.operator,
                         lambda blob: Host(args.dir).apply(blob))
    print(f'{name} joined. Hosts that send commands to it need "pqc_fleet update".')


def join(args):
    host = Host.create(args.dir, args.name, args.operator, args.command, args.address, args.network, args.dds_only, args.evidence_mb)
    pairing.join(host, args.authority, args.port, args.code)
    finish(host, args)


def serve(args):
    print(f'serving updates and renewals on {args.listen}:{args.port}', flush=True)
    pairing.serve(authority_of(args), args.listen, args.port,
                  changed=lambda blob: Host(args.dir).apply(blob))  # read again: other commands may have changed it


def authority_address(host: Host):
    if not host.info['authority']:
        raise Problem('this host holds the authority itself')
    address, port = host.info['authority'].rsplit(':', 1)
    return address, int(port)


def update(args):
    while True:
        host = Host(args.dir)
        try:
            changed = host.apply(pairing.fetch(host, *authority_address(host)))
            print(f"fleet version {host.info['version']}" + ('' if changed else ' (no change)'), flush=True)
        except (Problem, OSError, ValueError, KeyError, TypeError) as exc:  # with --every, try again later
            if not args.every:
                raise
            print(f'pqc_fleet: {exc}', file=sys.stderr, flush=True)
        if not args.every:
            return
        time.sleep(args.every)


def renew(args):
    host, local = Host(args.dir), (args.dir / 'authority').exists()
    before, environment, present = host.info['commands'], host.environment(), host.info['keys']
    unknown = set(args.remove_command or []) - set(before)
    if unknown:
        raise Problem(f'not a command topic of this host: {", ".join(sorted(unknown))}')
    host.info['commands'] = [t for t in dict.fromkeys([*before, *(args.command or [])]) if t not in (args.remove_command or [])]
    if local:  # whoever runs this may change the fleet
        authority_of(args).allow(host.info['name'], [t for t in host.info['commands'] if t not in before])
    renewal = host.renewal(args.revoke_old)
    host.apply(authority_of(args).renew(renewal) if local else
               pairing.ask(*authority_address(host), {'op': 'renew', 'request': renewal}).get('bundle', ''))
    if host.info['keys'] == present:
        raise Problem('the answer does not contain the new keys; the present ones stay in use')
    print('New keys are in use. Restart the nodes of this host now; the nodes of other hosts keep running.')
    if host.environment() != environment:
        print(f'The environment of the nodes has changed. In every shell and service that starts them, run first:\n  {host.profile()}')
    print('Then run "pqc_fleet update" on the other hosts. ' + (
        'From then on they refuse the old keys.' if args.revoke_old else
        f'They accept commands signed with the old key until {time.strftime("%H:%M", time.localtime(time.time() + OVERLAP))}, '
        'so that running nodes are not cut off.\nIf somebody may have copied the old keys, use "pqc_fleet renew --revoke-old" instead.'))


def allow(args):
    authority_of(args).allow(args.name, args.topic)
    print(f'{args.name} may take {", ".join(args.topic)}. Now run there: pqc_fleet renew' + ''.join(f' --command {t}' for t in args.topic) +
          f'\nFrom then on operator stations send these topics to {args.name} only.')


def revoke(args):
    host = Host(args.dir)
    if args.name == host.info['name']:
        raise Problem('this host holds the authority and cannot remove itself. If somebody may have copied its keys, use '
                      '"pqc_fleet renew --revoke-old"')
    host.apply(authority_of(args).revoke(args.name))
    print(f'{args.name} is removed. Now run "pqc_fleet update" on the other hosts:\n'
          '  signed command topics refuse it within about a second;\n'
          '  DDS refuses it once the nodes of a host are restarted. Hosts can be restarted one after the other.')


def network(args):
    host = Host(args.dir)
    host.info['network'] = args.mode
    if args.address:
        host.info['address'] = args.address
    if args.mode in ('vpn', 'classical') and not host.info['address']:
        raise Problem('--address is required')
    host.network_mode()
    host.refresh()
    print(f'network: {host.network_mode()}. Restart the nodes.')
    if args.address:
        renew(argparse.Namespace(dir=args.dir, command=None, remove_command=None, revoke_old=False))  # tells the others


def as_root(args):
    """/etc/ros2_pqc belongs to root. sudo drops the workspace from the environment, so it is handed over by name."""
    if os.geteuid() == 0 or args.dir != STANDARD and args.verb != 'check' or args.verb == 'check' and not args.root:
        return
    if args.verb == 'evidence' and os.access(args.dir / 'evidence', os.R_OK | os.X_OK):
        return
    names = ('PATH', 'PYTHONPATH', 'LD_LIBRARY_PATH', 'ROS_DOMAIN_ID', 'ROS2_PQC_DIR', *(check.SHELL if args.verb == 'check' else ()))
    keep = [f'{k}={os.environ[k]}' for k in names if k in os.environ]
    print('continuing with sudo' if args.verb == 'check' else f'{STANDARD} belongs to root; continuing with sudo', flush=True)
    try:
        os.execvp('sudo', ['sudo', 'env', *keep, *sys.argv])
    except OSError:
        raise Problem(f'run this as root, or use --dir for a directory of your own instead of {STANDARD}') from None


def check_command(args):
    sys.exit(check.run(Host(args.dir)))


def evidence_command(args):
    sys.exit(1 if evidence.run(Host(args.dir), args.print) else 0)


def main():
    parser = argparse.ArgumentParser(prog='pqc_fleet', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dir', type=Path, default=Path(os.environ.get('ROS2_PQC_DIR', STANDARD)), help='default: %(default)s')
    parser.add_argument('--user', default=os.environ.get('SUDO_USER'), help='user that runs the nodes; default: the one who called sudo')
    verbs = parser.add_subparsers(dest='verb', required=True, metavar='command')

    def member(p):
        p.add_argument('--name', required=True, help='name of this host in the fleet')
        p.add_argument('--command', action='append', default=[], metavar='TOPIC', help='topic that moves this robot: sign every message')
        p.add_argument('--operator', action='store_true', help='this host sends commands to robots')
        p.add_argument('--dds-only', action='append', default=[], metavar='TOPIC', help='topic with a command type that needs no signature per message')
        p.add_argument('--evidence-mb', type=int, default=EVIDENCE_MB, metavar='MB',
                       help='disk space per command topic for the signed commands that were accepted; 0: keep none (default: %(default)s)')
        p.add_argument('--address', default='', help='address at which other hosts reach this one')
        p.add_argument('--network', choices=NETWORKS, default='auto', help='auto: use --address if it belongs to a VPN, else stay on this host')

    p = verbs.add_parser('secure', help='protect this host and start a fleet')
    member(p)
    p.add_argument('--fleet', default='fleet')
    p.add_argument('--domain', type=int, default=int(os.environ.get('ROS_DOMAIN_ID') or 0), help='ROS_DOMAIN_ID; default: the present one')
    p.add_argument('--days', type=int, default=365, help='lifetime of the DDS certificates')
    p.set_defaults(run=secure)
    p = verbs.add_parser('invite', help='print a code and wait for one host to join')
    p.add_argument('--minutes', type=float, default=10)
    p.add_argument('--address', help='shown in the printed command')
    p.add_argument('--operator', action='store_true', help='the new host may be an operator station, which robots obey')
    p.set_defaults(run=invite)
    p = verbs.add_parser('join', help='protect this host as a member of an existing fleet')
    p.add_argument('authority', help='address printed by "invite"')
    p.add_argument('code')
    member(p)
    p.set_defaults(run=join)
    p = verbs.add_parser('check', help='find what is not protected. Exit code 1: something is not, 2: not everything could be checked')
    p.add_argument('--root', action='store_true', help='use sudo, to see the nodes of all users')
    p.set_defaults(run=check_command)
    p = verbs.add_parser('evidence', help='check the signatures of the commands that this host accepted')
    p.add_argument('--print', action='store_true', help='show every command')
    p.set_defaults(run=evidence_command)
    p = verbs.add_parser('network', help='choose how DDS leaves this host')
    p.add_argument('mode', choices=NETWORKS)
    p.add_argument('--address', default='')
    p.set_defaults(run=network)
    p = verbs.add_parser('update', help='fetch the present list of members')
    p.add_argument('--every', type=float, metavar='SECONDS', help='keep running')
    p.set_defaults(run=update)
    p = verbs.add_parser('renew', help='replace all keys of this host')
    p.add_argument('--command', action='append', metavar='TOPIC', help='one more topic that moves this robot')
    p.add_argument('--remove-command', action='append', metavar='TOPIC', help='no longer protect this topic with signatures')
    p.add_argument('--revoke-old', action='store_true', help='do not accept the old keys any more, because somebody may have copied them')
    p.set_defaults(run=renew)
    p = verbs.add_parser('allow', help='let a member take a new command topic')
    p.add_argument('name')
    p.add_argument('topic', nargs='+')
    p.set_defaults(run=allow)
    p = verbs.add_parser('revoke', help='remove a host from the fleet')
    p.add_argument('name')
    p.set_defaults(run=revoke)
    verbs.add_parser('serve', help='answer "update" and "renew" of other hosts').set_defaults(run=serve)
    for name in ('invite', 'join', 'serve'):
        verbs.choices[name].add_argument('--port', type=int, default=pairing.PORT)
    for name in ('invite', 'serve'):
        verbs.choices[name].add_argument('--listen', default='0.0.0.0')
    args = parser.parse_args()
    try:
        as_root(args)
        if args.user and os.geteuid() == 0 and args.user != 'root':
            account = pwd.getpwnam(args.user)
            Files.owner = (account.pw_uid, account.pw_gid)
        args.run(args)
    except KeyboardInterrupt:
        sys.exit(130)
    except (Problem, PermissionError, KeyError) as exc:
        print(f'pqc_fleet: {exc}', file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
