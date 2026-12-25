import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx

from fake_controller import SAMPLES, FakeController, control_response
from qarness_mock_daemon import background, constants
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


if __name__ == '__main__':
    unittest.main()
