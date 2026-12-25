import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import websockets.sync.server

from fake_controller import SAMPLES, FakeController, control_response
from qarness_mock_daemon import background, constants
from qarness_mock_daemon.errors import RefusedError
from qarness_mock_daemon.state import load_state, profile_paths, read_status, write_state
from test_connect import MOCK_ROOT, _FormParser

_PROFILE = 'bg'
_PAST = '2020-01-01T00:00:00.000Z'
_FUTURE = '2099-01-01T00:00:00.000Z'
# The command line as installed, with the HTTPS transport the fake controller speaks.
_CLI = "from qarness_mock_daemon import background, cli; background.TRANSPORT = 'https'; raise SystemExit(cli.main())"


def _wait_until(predicate: Any, timeout: float = 10.0) -> Any:
    deadline = time.monotonic() + timeout
    while not (value := predicate()):
        if time.monotonic() >= deadline:
            raise AssertionError('the expected state did not arrive')
        time.sleep(0.02)
    return value


def _answer_approval(start_url: str, *, approve: bool) -> None:
    """Do what the person does on the approval screen."""
    with httpx.Client(trust_env=False, timeout=5.0) as client:
        page = _FormParser()
        page.feed(client.get(start_url).text)
        answer = {'code': SAMPLES['code']} if approve else {'error': 'access_denied'}
        client.post(page.inputs['redirect_uri'], data=answer | {'state': page.inputs['state']})


def _refusal(code: str) -> tuple[int, dict[str, Any]]:
    return 401, {'error': {'code': code, 'retryable': False}}


def _refuse_until_signed_in_again(controller: FakeController) -> None:
    """The controller no longer knows the credential it issued, until it issues the next one."""
    known = len(controller.token_requests) + 1
    controller.control_handler = lambda payload: (
        (200, control_response(payload)) if len(controller.token_requests) >= known else _refusal('auth_expired')
    )


class BackgroundTest(unittest.TestCase):
    """Run ``start``, ``status`` and ``stop`` as processes, with a browser that only records what it was given."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.paths = profile_paths(_PROFILE, home=self.home)
        self.opened = self.home / 'opened'
        browser = self.home / 'browser'
        browser.write_text(f'#!/bin/sh\necho "$1" >> "{self.opened}"\n')
        browser.chmod(0o700)
        self.env = os.environ | {
            'HOME': str(self.home),
            'BROWSER': f'{browser} %s',
            'PYTHONPATH': os.pathsep.join(filter(None, (str(MOCK_ROOT), os.environ.get('PYTHONPATH')))),
        }
        self.controller = FakeController().start()
        self.addCleanup(self.controller.close)
        self.addCleanup(self._end_daemon)

    def _end_daemon(self) -> None:
        # Only the daemon of this test's home: the pid is read while its lock is held.
        pid = background.running_pid(self.paths)
        if pid is not None:
            os.kill(pid, signal.SIGKILL)

    def _spawn(self, *args: str) -> subprocess.Popen[str]:
        process = subprocess.Popen(
            [sys.executable, '-c', _CLI, *args, '--profile', _PROFILE],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(process.kill)
        return process

    def _cli(self, *args: str) -> tuple[int, str]:
        process = self._spawn(*args)
        out, err = process.communicate(timeout=30)
        return process.returncode, out + err

    def _opened(self) -> list[str]:
        return self.opened.read_text().split() if self.opened.exists() else []

    def _wait_for_approval_screen(self, count: int) -> str:
        return _wait_until(lambda: self._opened()[count - 1 : count])[0]

    def _wait_for_phase(self, phase: str) -> None:
        _wait_until(lambda: read_status(self.paths).get('phase') == phase)

    def _connect_first(self) -> str:
        """Start with no registration, approve, and return what ``start`` printed."""
        process = self._spawn('start', '--server', self.controller.origin)
        _answer_approval(self._wait_for_approval_screen(1), approve=True)
        out, err = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 0, err)
        return out

    def _set_expiry(self, expires_at: str) -> None:
        state = load_state(self.paths)
        state['registration']['expires_at'] = expires_at
        write_state(self.paths, state)

    def test_start_connects_once_keeps_running_and_stops(self) -> None:
        code, output = self._cli('start')
        self.assertEqual(code, 1)
        self.assertIn('start --server URL', output)

        self.assertIn('연결됨', self._connect_first())
        pid = background.running_pid(self.paths)
        self.assertIsNotNone(pid)
        # Its own session, so closing the terminal does not reach it.
        self.assertEqual(os.getsid(pid), pid)

        code, output = self._cli('start')
        self.assertEqual(code, 0)
        self.assertIn('이미 실행 중', output)
        self.assertEqual(background.running_pid(self.paths), pid)
        for refused in ('reset', 'run'):
            code, output = self._cli(refused)
            self.assertEqual(code, 1)
            self.assertIn('the profile is already in use', output)
        code, output = self._cli('status')
        for expected in ('실행 중 (pid', self.controller.origin, '연결: 연결됨', str(self.paths.log)):
            self.assertIn(expected, output)

        code, output = self._cli('stop')
        self.assertEqual((code, output), (0, '종료했습니다\n'))
        self.assertIsNone(background.running_pid(self.paths))
        self.assertIn('실행 중 아님', self._cli('status')[1])
        self.assertIn('없습니다', self._cli('stop')[1])

        code, output = self._cli('start')
        self.assertEqual(code, 0, output)
        self.assertIn('연결됨', output)
        self.assertEqual(len(self._opened()), 1)
        self.assertEqual(len(self.controller.prepare_requests), 1)

        self.assertEqual(stat.S_IMODE(self.paths.log.stat().st_mode), 0o600)
        log = self.paths.log.read_text()
        self.assertIn('connected', log)
        for secret in (SAMPLES['access_token'], SAMPLES['code'], self._opened()[0]):
            self.assertNotIn(secret, log)

    def test_another_server_is_connected_anew(self) -> None:
        self._connect_first()
        self._cli('stop')
        with FakeController() as other:
            process = self._spawn('start', '--server', other.origin)
            _answer_approval(self._wait_for_approval_screen(2), approve=True)
            _out, err = process.communicate(timeout=30)
            self.assertEqual(process.returncode, 0, err)
            self.assertEqual(other.prepare_requests[0]['intent'], 'register')
            self.assertEqual(load_state(self.paths)['server_origin'], other.origin)
            self._cli('stop')

    def test_a_lost_registration_opens_the_browser_once_and_registers_anew(self) -> None:
        self._connect_first()
        self._cli('stop')
        self._set_expiry(_FUTURE)
        _refuse_until_signed_in_again(self.controller)

        code, output = self._cli('start')
        self.assertEqual(code, 0, output)
        self.assertIn('브라우저에서 승인', output)
        _answer_approval(self._wait_for_approval_screen(2), approve=True)
        self._wait_for_phase('connected')

        self.assertEqual(self.controller.prepare_requests[-1]['intent'], 'register')
        self.assertEqual(self.controller.prepare_headers[-1], {})
        self.assertEqual(len(self._opened()), 2)

    def test_an_expired_credential_resumes_and_a_refused_approval_is_not_repeated(self) -> None:
        self._connect_first()
        self._cli('stop')
        self._set_expiry(_PAST)
        _refuse_until_signed_in_again(self.controller)

        self._cli('start')
        _answer_approval(self._wait_for_approval_screen(2), approve=False)
        _wait_until(lambda: background.running_pid(self.paths) is None)

        self.assertEqual(self.controller.prepare_requests[-1]['intent'], 'resume')
        self.assertEqual(len(self._opened()), 2)
        output = self._cli('status')[1]
        for expected in ('실행 중 아님', '승인하지 않았습니다', '할 일: start', '--new'):
            self.assertIn(expected, output)

    def test_stop_ends_a_daemon_that_is_waiting_for_an_approval(self) -> None:
        self._connect_first()
        self._cli('stop')
        _refuse_until_signed_in_again(self.controller)
        self._cli('start')
        self._wait_for_approval_screen(2)

        self.assertEqual(self._cli('stop'), (0, '종료했습니다\n'))
        self.assertIn('종료 요청', self._cli('status')[1])

    def test_a_disconnected_pc_stops_without_opening_the_browser(self) -> None:
        self._connect_first()
        self._cli('stop')
        self.controller.control_handler = lambda _payload: _refusal('stale_epoch')

        code, output = self._cli('start')
        self.assertEqual(code, 1)
        self.assertIn('stale_epoch', output)
        _wait_until(lambda: background.running_pid(self.paths) is None)
        self.assertIn('웹에서 연결을 해제', self._cli('status')[1])
        self.assertEqual(len(self._opened()), 1)

    def test_a_socket_closed_on_a_lost_registration_still_signs_in_again(self) -> None:
        self._connect_first()
        self._cli('stop')
        # A session that was working, then one request closed without a reason, then the refusal that has one.
        answers = iter([None] * 4 + [(400, {'error': {'code': 'invalid_request', 'retryable': False}})])
        self.controller.control_handler = lambda payload: (
            next(answers, _refusal('auth_expired')) or (200, control_response(payload))
        )
        screens: list[str] = []

        def deny(url: str) -> bool:
            screens.append(url)
            threading.Thread(target=_answer_approval, args=(url,), kwargs={'approve': False}, daemon=True).start()
            return True

        with (
            patch.dict(os.environ, {'HOME': str(self.home)}),
            patch.object(constants, 'HTTPS_POLL_SECONDS', 0.05),
            patch('webbrowser.open', deny),
            patch('builtins.print'),
        ):
            background._Daemon(_PROFILE, 'https').serve()

        self.assertEqual(len(screens), 1)
        self.assertEqual(read_status(self.paths)['reason'], '브라우저에서 승인하지 않았습니다')

    def _serve_in_process(self, daemon: background._Daemon, *, on_screen: Any = None) -> list[str]:
        """Run the daemon here, refusing whatever approval screen it opens; return those screens."""
        screens: list[str] = []

        def open_screen(url: str) -> bool:
            screens.append(url)
            answer = on_screen or (lambda shown: _answer_approval(shown, approve=False))
            threading.Thread(target=answer, args=(url,), daemon=True).start()
            return True

        with patch('webbrowser.open', open_screen), patch('builtins.print'):
            daemon.serve()
        return screens

    def _registered_daemon(self, transport: str = 'https') -> background._Daemon:
        self._connect_first()
        self._cli('stop')
        home = patch.dict(os.environ, {'HOME': str(self.home)})
        home.start()
        self.addCleanup(home.stop)
        return background._Daemon(_PROFILE, transport)

    def test_no_approval_screen_opens_after_a_stop_request(self) -> None:
        daemon = self._registered_daemon()

        def refused_while_stopping(**_kwargs: object) -> None:
            daemon.on_signal(signal.SIGTERM, None)
            raise RefusedError('auth_expired', 'auth_expired: sign in again to reconnect')

        with patch.object(background, 'run', refused_while_stopping):
            screens = self._serve_in_process(daemon)

        self.assertEqual(screens, [])
        self.assertEqual(read_status(self.paths)['reason'], '종료 요청을 받았습니다')

    def test_a_stop_request_during_the_token_exchange_still_saves_the_credential(self) -> None:
        daemon = self._registered_daemon()
        _refuse_until_signed_in_again(self.controller)

        def stop_then_answer(controller: FakeController) -> dict[str, Any]:
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(0.2)
            return controller.token_response() | {'access_token': 'second-synthetic-token'}

        self.controller.token_responses.append((200, stop_then_answer))
        previous = signal.signal(signal.SIGTERM, daemon.on_signal)
        self.addCleanup(signal.signal, signal.SIGTERM, previous)

        self._serve_in_process(daemon, on_screen=lambda url: _answer_approval(url, approve=True))

        self.assertEqual(load_state(self.paths)['registration']['access_token'], 'second-synthetic-token')
        self.assertEqual(read_status(self.paths)['reason'], '종료 요청을 받았습니다')

    def test_an_interrupted_write_leaves_no_temporary_file(self) -> None:
        with patch('os.replace', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            write_state(self.paths, {'registration': {'access_token': 'synthetic-token'}})

        self.assertEqual(list(self.paths.directory.glob('.tmp-*')), [])

    def test_a_credential_about_to_expire_by_this_clock_counts_as_expired(self) -> None:
        soon = datetime.now(UTC) + timedelta(seconds=constants.CLOCK_SKEW_SECONDS - 1)
        write_state(self.paths, {'registration': {'expires_at': soon.isoformat()}})
        with patch.dict(os.environ, {'HOME': str(self.home)}):
            self.assertTrue(background._Daemon(_PROFILE, 'https')._credential_expired())

    def test_a_close_is_retried_again_only_after_a_connection_that_held(self) -> None:
        for held, expected_runs in ((0, 3), (3600, 2)):
            with self.subTest(held=held):
                runs: list[int] = []

                def closing(**kwargs: Any) -> None:
                    runs.append(1)
                    if len(runs) == 3:
                        return
                    kwargs['report'](None)
                    kwargs['report'](None)
                    raise RefusedError('invalid_request', 'invalid_request: the controller closed the connection')

                with (
                    patch.dict(os.environ, {'HOME': str(self.home)}),
                    patch.object(background, 'run', closing),
                    patch.object(background, 'HELD_CONNECTION_SECONDS', held),
                ):
                    background._Daemon(_PROFILE, 'https').serve()

                self.assertEqual(len(runs), expected_runs)

    def test_over_websocket_a_close_then_auth_expired_opens_one_approval_screen(self) -> None:
        daemon = self._registered_daemon('wss')
        handshakes: list[str] = []
        refusal = json.dumps({'error': {'code': 'auth_expired', 'retryable': False}})

        def admit(connection: Any, _request: Any) -> Any:
            handshakes.append('seen')
            return connection.respond(HTTPStatus.UNAUTHORIZED, refusal) if len(handshakes) > 1 else None

        def answer_the_opening_then_close(connection: Any) -> None:
            # Hello, heartbeat, reconcile and claim: the session is working when the next request is closed on.
            for _ in range(4):
                connection.send(json.dumps(control_response(json.loads(connection.recv()))))
            connection.recv()
            connection.close(code=1008)

        server = websockets.sync.server.serve(
            answer_the_opening_then_close, '127.0.0.1', 0, compression=None, process_request=admit
        )
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        state = load_state(self.paths)
        state['server_origin'] = f'http://127.0.0.1:{server.socket.getsockname()[1]}'
        write_state(self.paths, state)
        # The fake socket server takes no POST, so the sign-in goes to the fake controller.
        connect = background.connect

        with (
            patch.object(constants, 'HEARTBEAT_INTERVAL_SECONDS', 0.05),
            patch.object(
                background, 'connect', lambda **kwargs: connect(**kwargs | {'server': self.controller.origin})
            ),
        ):
            screens = self._serve_in_process(daemon)

        self.assertEqual(len(handshakes), 2)
        self.assertEqual(len(screens), 1)
        self.assertEqual(read_status(self.paths)['reason'], '브라우저에서 승인하지 않았습니다')


if __name__ == '__main__':
    unittest.main()
