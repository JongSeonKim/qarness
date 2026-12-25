"""Command line entry point for the standalone mock daemon."""

import argparse
import signal
import sys
import threading

from collections.abc import Sequence

from qarness_mock_daemon import background
from qarness_mock_daemon.connect import connect
from qarness_mock_daemon.constants import CLI_VERSION, SCENES
from qarness_mock_daemon.errors import MockDaemonError
from qarness_mock_daemon.run import run
from qarness_mock_daemon.state import (
    ProfileLock,
    profile_paths,
    read_scene,
    reset_profile,
    write_scene,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='qarness-mock-daemon',
        description='Mock daemon for the qarness PC control contract',
        epilog='Scenes: ' + ', '.join(SCENES),
    )
    parser.add_argument('--version', action='version', version=CLI_VERSION)
    commands = parser.add_subparsers(dest='command', required=True)
    connect_command = commands.add_parser('connect', help='register this PC through browser or device-code login')
    connect_command.add_argument('--server', required=True, help='controller origin')
    connect_command.add_argument('--profile', default='default', help='profile name (default: default)')
    connect_command.add_argument('--device-code', action='store_true', help='use device-code login')
    intent = connect_command.add_mutually_exclusive_group()
    intent.add_argument('--new', action='store_true', help='register anew even though this profile has a registration')
    intent.add_argument('--replace', action='store_true', help='take over from the PC that is registered now')
    intent.add_argument('--resume', action='store_true', help='re-authenticate an existing registration')
    run_command = commands.add_parser('run', help='negotiate and keep sending control requests')
    run_command.add_argument('--profile', default='default', help='profile name (default: default)')
    run_command.add_argument('--transport', choices=('wss', 'https'), default='wss', help='control transport')
    scene_command = commands.add_parser('scene', help='read or select the mock scene')
    scene_command.add_argument('name', nargs='?', choices=SCENES)
    scene_command.add_argument('--profile', default='default', help='profile name (default: default)')
    reset_command = commands.add_parser('reset', help='remove local state and scene files')
    reset_command.add_argument('--profile', default='default', help='profile name (default: default)')
    start_command = commands.add_parser('start', help='connect if needed and keep running in the background')
    start_command.add_argument('--server', help='controller origin (default: the saved one)')
    start_command.add_argument('--profile', default='default', help='profile name (default: default)')
    stop_command = commands.add_parser('stop', help='stop the background daemon')
    stop_command.add_argument('--profile', default='default', help='profile name (default: default)')
    status_command = commands.add_parser('status', help='show the background daemon and its connection')
    status_command.add_argument('--profile', default='default', help='profile name (default: default)')
    return parser


def _stop_on_signals() -> threading.Event:
    """Stop the run loop on Ctrl-C or SIGTERM so that it closes its connection normally."""
    stop_event = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda _number, _frame: stop_event.set())
    return stop_event


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == 'connect':
            result = connect(
                server=args.server,
                profile=args.profile,
                device_code=args.device_code,
                resume=args.resume,
                replace=args.replace,
                new=args.new,
            )
            print(result.outcome)
            if result.hint is not None:
                print(result.hint, file=sys.stderr)
            return 0
        if args.command == 'run':
            run(profile=args.profile, transport=args.transport, stop_event=_stop_on_signals())
            return 0
        if args.command in ('start', 'stop', 'status'):
            return background.command(args.command, profile=args.profile, server=getattr(args, 'server', None))
        if args.command == 'scene':
            paths = profile_paths(args.profile)
            if args.name is None:
                current = read_scene(paths)
                print('\n'.join(SCENES))
                print(f'current: {current}')
                return 0
            write_scene(paths, args.name)
            print(f'current: {args.name}')
            return 0
        if args.command == 'reset':
            paths = profile_paths(args.profile)
            with ProfileLock(paths):
                reset_profile(paths)
            print('reset')
            return 0
    except MockDaemonError as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 1
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
