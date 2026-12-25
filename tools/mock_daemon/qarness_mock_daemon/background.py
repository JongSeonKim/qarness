"""The daemon that ``start`` leaves running, and the ``stop`` and ``status`` commands for it.

The background process holds the profile lock for its whole life, so ``run``, ``connect`` and ``reset`` are refused
as they are beside any other command. It also holds ``daemon.lock``, which names its process: a pid is signalled
only while that lock is held, because a pid left in a file may have passed to another process.
"""

import fcntl
import logging
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time

from datetime import UTC, datetime, timedelta
from logging.handlers import RotatingFileHandler
from typing import Any, Literal

import httpx

from qarness_mock_daemon.connect import connect
from qarness_mock_daemon.constants import CLOCK_SKEW_SECONDS, RECONCILE_INTERVAL_SECONDS
from qarness_mock_daemon.errors import MockDaemonError, ProfileLockedError, RefusedError
from qarness_mock_daemon.origin import normalize_origin
from qarness_mock_daemon.run import Transport, run
from qarness_mock_daemon.state import (
    ProfileLock,
    ProfilePaths,
    load_state,
    profile_paths,
    read_status,
    write_status,
)

# The transport of the daemon that ``start`` launches.
TRANSPORT: Transport = 'wss'
# How long ``start`` waits to hear how the first connection went, and ``stop`` for the daemon to end.
START_WAIT_SECONDS = 15
STOP_WAIT_SECONDS = 20
LOG_MAX_BYTES = 256 * 1024
# A connection that lasted this long has sent every periodic request at least once.
HELD_CONNECTION_SECONDS = 2 * RECONCILE_INTERVAL_SECONDS

_RESTART_HINT = 'start를 다시 실행하세요'

Phase = Literal['connecting', 'connected', 'retrying', 'signing_in', 'stopped']

_PHASE_TEXT: dict[str, str] = {
    'connecting': '연결 중',
    'connected': '연결됨',
    'retrying': '연결 안 됨, 다시 시도 중',
    'signing_in': '브라우저 승인 대기',
    'stopped': '연결 안 됨',
}


def running_pid(paths: ProfilePaths) -> int | None:
    """The process of the profile's background daemon, or ``None`` when none is running."""
    try:
        fd = os.open(paths.daemon, os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return int(os.read(fd, 32))
        return None
    finally:
        os.close(fd)


def _said_by(paths: ProfilePaths, pid: int | None) -> dict[str, Any]:
    """The status that process ``pid`` wrote, or the last one written when no daemon is running."""
    said = read_status(paths)
    return said if pid is None or said.get('pid') == pid else {}


def _claim_identity(paths: ProfilePaths) -> int:
    """Publish this process in ``daemon.lock``: the file is locked and filled before it takes that name."""
    fd, temporary = tempfile.mkstemp(prefix='.tmp-', dir=paths.directory)
    fcntl.flock(fd, fcntl.LOCK_EX)
    os.write(fd, str(os.getpid()).encode())
    os.replace(temporary, paths.daemon)
    return fd


def _logger(paths: ProfilePaths) -> logging.Logger:
    handler = RotatingFileHandler(paths.log, maxBytes=LOG_MAX_BYTES, backupCount=1, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    logger = logging.getLogger(__name__)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(handler)
    paths.log.chmod(0o600)
    return logger


class _Daemon:
    """Keep one profile connected, signing in again when the controller no longer knows its credential."""

    def __init__(self, profile: str, transport: Transport) -> None:
        self.profile = profile
        self.transport: Transport = transport
        self.paths = profile_paths(profile)
        self.stop_event = threading.Event()
        self.connected = False
        self.connected_since: float | None = None
        self.reopened_after_close = False
        self.signed_in_again = False
        self.server = ''
        self.said: tuple[Phase, str | None] | None = None
        self.log: logging.Logger | None = None

    def on_signal(self, _number: int, _frame: object) -> None:
        self.stop_event.set()

    def say(self, phase: Phase, reason: str | None = None, hint: str | None = None) -> None:
        if self.said == (phase, reason):
            return
        self.said = (phase, reason)
        write_status(
            self.paths,
            {'pid': os.getpid(), 'server': self.server, 'phase': phase, 'reason': reason, 'hint': hint},
        )
        if self.log is not None:
            self.log.info('%s%s', phase, f': {reason}' if reason else '')

    def report(self, reason: str | None) -> None:
        if reason is None:
            self.connected = True
            self.signed_in_again = False
            if self.connected_since is None:
                self.connected_since = time.monotonic()
            if time.monotonic() - self.connected_since >= HELD_CONNECTION_SECONDS:
                self.reopened_after_close = False
            self.say('connected')
        else:
            self.connected_since = None
            self.say('retrying', reason)

    def serve(self) -> int:
        identity: int | None = None
        try:
            with ProfileLock(self.paths):
                identity = _claim_identity(self.paths)
                self.log = _logger(self.paths)
                try:
                    self.server = str(load_state(self.paths).get('server_origin') or '')
                    self.say('connecting')
                    self._keep_connected()
                except MockDaemonError as exc:
                    self.say('stopped', str(exc), _RESTART_HINT)
                except Exception as exc:
                    # Only the kind: the message of an unexpected error may quote what it was handling.
                    self.say('stopped', f'unexpected {type(exc).__name__}', _RESTART_HINT)
                    return 1
        except ProfileLockedError:
            return 1
        finally:
            if self.log is not None:
                for handler in list(self.log.handlers):
                    self.log.removeHandler(handler)
                    handler.close()
            if identity is not None:
                os.close(identity)
        return 0

    def _keep_connected(self) -> None:
        while not self.stop_event.is_set():
            expired = self._credential_expired()
            self.connected = False
            self.connected_since = None
            try:
                run(
                    profile=self.profile,
                    transport=self.transport,
                    stop_event=self.stop_event,
                    report=self.report,
                    held=True,
                )
            except RefusedError as exc:
                # A controller that loses the registration during a session only closes the socket. One more
                # connection gets the refusal that says so.
                if exc.code == 'invalid_request' and self.connected and not self.reopened_after_close:
                    self.reopened_after_close = True
                    continue
                if exc.code == 'stale_epoch':
                    self.say(
                        'stopped',
                        str(exc),
                        '웹에서 연결을 해제했거나 다른 PC로 바꿨습니다. 다시 쓰려면 start를 실행하세요',
                    )
                    return
                if exc.code != 'auth_expired' or self.signed_in_again:
                    self.say('stopped', str(exc), _RESTART_HINT)
                    return
                if not self._sign_in_again(expired=expired or self._credential_expired()):
                    return
                self.reopened_after_close = False
            else:
                break
        self.say('stopped', '종료 요청을 받았습니다')

    def _credential_expired(self) -> bool:
        registration = load_state(self.paths).get('registration')
        expires_at = registration.get('expires_at') if isinstance(registration, dict) else None
        # The controller judges by its own clock, which may be ahead of this one.
        try:
            return datetime.fromisoformat(str(expires_at)) <= datetime.now(UTC) + timedelta(seconds=CLOCK_SKEW_SECONDS)
        except (ValueError, TypeError):
            return True

    def _sign_in_again(self, *, expired: bool) -> bool:
        """Open the approval screen once; say why and what to do when it does not end in a connection."""
        self.signed_in_again = True
        # A credential refused before its time means the controller has lost the registration.
        self.say(
            'signing_in',
            '자격의 기한이 지나 다시 인증합니다' if expired else '서버에 등록이 없어 새로 연결합니다',
            '열린 브라우저 화면에서 승인하세요',
        )
        hint = 'start를 다시 실행하면 승인 화면을 다시 엽니다'
        if expired:
            hint += (
                f'. 웹에 등록이 없다고 나오면 connect --server {self.server} --profile {self.profile} --new 후 '
                'start를 실행하세요'
            )
        try:
            result = connect(
                server=self.server,
                profile=self.profile,
                resume=expired,
                new=not expired,
                held=True,
                stop_event=self.stop_event,
            )
        except MockDaemonError as exc:
            self.say('stopped', str(exc), hint)
            return False
        except httpx.HTTPError:
            self.say('stopped', '서버에 연결할 수 없어 승인 화면을 열지 못했습니다', hint)
            return False
        # A stop request ends the loop, which says so; an approval that made it through is already saved.
        if self.stop_event.is_set():
            return True
        if result.outcome != 'connected':
            self.say('stopped', '브라우저에서 승인하지 않았습니다', hint)
            return False
        self.say('connecting')
        return True


def _status_lines(paths: ProfilePaths) -> list[str]:
    pid = running_pid(paths)
    status = _said_by(paths, pid)
    server = (status.get('server') if pid is not None else None) or load_state(paths).get('server_origin')
    lines = [
        f'실행: 실행 중 (pid {pid})' if pid is not None else '실행: 실행 중 아님',
        f'서버: {server or "저장한 주소 없음"}',
    ]
    phase = str(status.get('phase'))
    if pid is None:
        lines.append('연결: 연결 안 됨')
        if status and phase != 'stopped':
            lines.append('까닭: 대몬이 마지막 상태를 남기지 못하고 끝났습니다')
    else:
        lines.append(f'연결: {_PHASE_TEXT.get(phase, "연결 중")}')
    if status.get('reason') and (pid is not None or phase == 'stopped'):
        lines.append(f'까닭: {status["reason"]}')
        if status.get('hint'):
            lines.append(f'할 일: {status["hint"]}')
    lines.append(f'로그: {paths.log}')
    return lines


def status(*, profile: str) -> int:
    print('\n'.join(_status_lines(profile_paths(profile))))
    return 0


def stop(*, profile: str) -> int:
    paths = profile_paths(profile)
    pid = running_pid(paths)
    if pid is None:
        print('실행 중인 백그라운드 대몬이 없습니다')
        return 0
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + STOP_WAIT_SECONDS
    while running_pid(paths) == pid:
        if time.monotonic() >= deadline:
            raise MockDaemonError(f'the daemon (pid {pid}) did not stop in time')
        time.sleep(0.05)
    print('종료했습니다')
    return 0


def _already_running(paths: ProfilePaths, server: str | None) -> int:
    running_server = _said_by(paths, running_pid(paths)).get('server')
    if server is not None and running_server and server != running_server:
        print(f'다른 서버({running_server})에 연결하는 대몬이 실행 중입니다. stop 후 다시 start를 실행하세요')
        return 1
    print('이미 실행 중입니다')
    print('\n'.join(_status_lines(paths)))
    return 0


def start(*, server: str | None, profile: str) -> int:
    paths = profile_paths(profile)
    origin = None if server is None else normalize_origin(server)
    if running_pid(paths) is not None:
        return _already_running(paths, origin)
    state = load_state(paths)
    saved = state.get('server_origin')
    if origin is None:
        if not isinstance(saved, str):
            raise MockDaemonError('no server is saved for this profile; run start --server URL')
        origin = normalize_origin(saved)
    if saved == origin and isinstance(state.get('registration'), dict):
        # Refuse here, where it can be shown, when another command is using the profile.
        with ProfileLock(paths):
            pass
    else:
        try:
            result = connect(server=origin, profile=profile)
        except httpx.HTTPError:
            raise MockDaemonError('the server could not be reached') from None
        if result.outcome != 'connected':
            print('승인하지 않아 시작하지 않았습니다')
            if result.hint is not None:
                print(result.hint, file=sys.stderr)
            return 1
    return _launch(paths, profile)


def _launch(paths: ProfilePaths, profile: str) -> int:
    # A new session keeps the daemon alive after the terminal that started it has closed.
    process = subprocess.Popen(
        [sys.executable, '-P', '-m', __spec__.name, profile, TRANSPORT],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + START_WAIT_SECONDS
    while True:
        ended = process.poll() is not None
        said = read_status(paths)
        phase = said.get('phase') if said.get('pid') == process.pid else None
        if phase not in (None, 'connecting') or ended or time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    if phase == 'connected':
        print(f'연결됨: {said["server"]} (pid {process.pid})')
        print(f'로그: {paths.log}')
        return 0
    if phase == 'signing_in':
        print(f'{said["reason"]}. 브라우저에서 승인하면 이어서 연결합니다. status로 확인하세요')
        return 0
    if phase == 'retrying':
        print(f'아직 연결되지 않았습니다: {said["reason"]}. 백그라운드에서 다시 시도합니다')
    elif phase == 'stopped':
        print(f'대몬이 멈췄습니다: {said["reason"]}')
        if said.get('hint'):
            print(f'할 일: {said["hint"]}')
    elif ended:
        if running_pid(paths) is not None:
            return _already_running(paths, None)
        print('대몬을 시작하지 못했습니다')
    else:
        print('아직 연결을 확인하지 못했습니다. status로 확인하세요')
    print(f'로그: {paths.log}')
    return 1


def command(name: str, *, profile: str, server: str | None) -> int:
    """Run one of ``start``, ``stop`` and ``status``."""
    if name == 'start':
        return start(server=server, profile=profile)
    return stop(profile=profile) if name == 'stop' else status(profile=profile)


def main(argv: list[str]) -> int:
    profile, transport = argv
    os.umask(0o077)
    daemon = _Daemon(profile, 'https' if transport == 'https' else 'wss')
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, daemon.on_signal)
    return daemon.serve()


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
