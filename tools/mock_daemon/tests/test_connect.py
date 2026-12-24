import base64
import hashlib
import html.parser
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from pathlib import Path
from typing import Any
from uuid import UUID

import httpx

from fake_controller import REPO_ROOT, SAMPLES, FakeController, load_fixture
from qarness_mock_daemon.constants import CALLBACK_REFUSED_TEXT
from qarness_mock_daemon.errors import MockDaemonError
from qarness_mock_daemon.origin import normalize_origin
from qarness_mock_daemon.state import ProfileLock, profile_paths, write_scene, write_state

MOCK_ROOT = REPO_ROOT / 'tools' / 'mock_daemon'
_SECRET_TOKENS = (
    SAMPLES['access_token'],
    SAMPLES['code'],
    'example-state',
)
_TIME_PATTERN = r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'


class _FormParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.action: str | None = None
        self.method: str | None = None
        self.inputs: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == 'form':
            self.action = values.get('action')
            self.method = values.get('method')
        elif tag == 'input' and values.get('type') == 'hidden':
            name = values.get('name')
            value = values.get('value')
            if name is not None and value is not None:
                self.inputs[name] = value


def _substitute(value: str, bindings: dict[str, str]) -> str:
    result = value
    for name, replacement in bindings.items():
        result = result.replace(f'${{{name}}}', replacement)
    return result


def _pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()


class _CapturedProcess:
    def __init__(self, process: subprocess.Popen[str]) -> None:
        self.process = process
        self.stdout_lines: list[str] = []
        self.stderr_lines: list[str] = []
        self.start_url: str | None = None
        self.url_event = threading.Event()
        self._stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _read_stdout(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self.stdout_lines.append(line)
            if line.startswith('Start URL: '):
                self.start_url = line.removeprefix('Start URL: ').strip()
                self.url_event.set()

    def _read_stderr(self) -> None:
        assert self.process.stderr is not None
        for line in self.process.stderr:
            self.stderr_lines.append(line)

    def wait_for_start_url(self, timeout: float = 10.0) -> str | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.url_event.is_set():
                return self.start_url
            if self.process.poll() is not None:
                self._stdout_thread.join(timeout=1.0)
                return self.start_url
            self.url_event.wait(0.05)
        return None

    def finish(self, timeout: float = 10.0) -> tuple[int, str, str]:
        code = self.process.wait(timeout=timeout)
        self._stdout_thread.join(timeout=1.0)
        self._stderr_thread.join(timeout=1.0)
        self._close_pipes()
        return code, ''.join(self.stdout_lines), ''.join(self.stderr_lines)

    def kill(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=5)
        self._stdout_thread.join(timeout=1.0)
        self._stderr_thread.join(timeout=1.0)
        self._close_pipes()

    def _close_pipes(self) -> None:
        for stream in (self.process.stdout, self.process.stderr):
            if stream is not None and not stream.closed:
                stream.close()


class ConnectTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.home = Path(self._temp.name)
        self.env = os.environ.copy()
        self.env.update({
            'HOME': str(self.home),
            'BROWSER': 'true',
            'PYTHONPATH': str(MOCK_ROOT) + (os.pathsep + self.env['PYTHONPATH'] if self.env.get('PYTHONPATH') else ''),
        })

    def tearDown(self) -> None:
        self._temp.cleanup()

    def _command(self, *args: str) -> list[str]:
        return [sys.executable, '-m', 'qarness_mock_daemon.cli', *args]

    def _run_cli(self, *args: str, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            self._command(*args),
            cwd=MOCK_ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _start_connect(self, server: str, profile: str = 'default', *extra: str) -> _CapturedProcess:
        process = subprocess.Popen(
            self._command('connect', '--server', server, '--profile', profile, *extra),
            cwd=MOCK_ROOT,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        return _CapturedProcess(process)

    def _start_form(self, start_url: str) -> tuple[_FormParser, str]:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=2.0) as client:
            response = client.get(start_url)
        self.assertEqual(response.status_code, 200)
        parser = _FormParser()
        parser.feed(response.text)
        self.assertEqual(parser.method, 'post')
        return parser, response.text

    def _assert_permissions(self, paths: Any) -> None:
        self.assertEqual(stat.S_IMODE(paths.directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(paths.directory.parent.stat().st_mode), 0o700)
        if paths.state.exists():
            self.assertEqual(stat.S_IMODE(paths.state.stat().st_mode), 0o600)
        if paths.scene.exists():
            self.assertEqual(stat.S_IMODE(paths.scene.stat().st_mode), 0o600)
        self.assertEqual(list(paths.directory.glob('.tmp-*')), [])

    def test_browser_connect_follows_the_example_and_stores_only_the_credential(
        self,
    ) -> None:
        fixture = load_fixture('registration-browser.json')
        authorize_step = next(step for step in fixture['steps'] if step['id'] == 'authorize')
        token_step = next(step for step in fixture['steps'] if step['id'] == 'token')
        with FakeController() as controller:
            process = self._start_connect(controller.origin)
            try:
                start_url = process.wait_for_start_url()
                self.assertIsNotNone(start_url)
                self.assertTrue(start_url.startswith('http://127.0.0.1:'))
                parser, page = self._start_form(start_url)
                self.assertEqual(parser.action, f'{controller.origin}/v1/auth/authorize')
                self.assertIn('document.getElementById("authorize").submit()', page)
                form = parser.inputs
                self.assertEqual(len(form['code_challenge']), 43)
                self.assertEqual(form['code_challenge_method'], 'S256')
                callback_url = form['redirect_uri']
                self.assertRegex(
                    callback_url,
                    r'^http://127\.0\.0\.1:[1-9][0-9]{0,4}/callback$',
                )
                self.assertNotEqual(
                    callback_url,
                    f'http://127.0.0.1:{start_url.split(":")[2].split("/")[0]}/callback',
                )

                bindings = {
                    'registration_request_id': form['registration_request_id'],
                    'redirect_uri': callback_url,
                    'state': form['state'],
                    'code_challenge': form['code_challenge'],
                }
                expected_authorize = {
                    key: _substitute(value, bindings) for key, value in authorize_step['request']['form'].items()
                }
                self.assertEqual(form, expected_authorize)

                prepare = controller.prepare_requests[0]
                prepare_fixture = fixture['steps'][0]['request']['json']
                self.assertEqual(set(prepare), set(prepare_fixture))
                self.assertEqual(prepare['intent'], prepare_fixture['intent'])
                self.assertEqual(prepare['login_method'], prepare_fixture['login_method'])
                self.assertEqual(prepare['isolation'], prepare_fixture['isolation'])
                self.assertRegex(prepare['observed_at'], _TIME_PATTERN)
                self.assertEqual(prepare['device_name'], '모의 · default')
                self.assertTrue(prepare['os'])
                self.assertTrue(prepare['arch'])
                device_id = prepare['device_id']
                self.assertEqual(UUID(device_id).version, 4)

                paths = profile_paths('default', home=self.home)
                early = json.loads(paths.state.read_text(encoding='utf-8'))
                self.assertEqual(early['device_id'], device_id)
                self.assertEqual(early['server_origin'], controller.origin)
                self.assertNotIn('registration', early)

                with httpx.Client(trust_env=False, follow_redirects=False, timeout=2.0) as client:
                    wrong_state = client.post(
                        callback_url,
                        data={'code': SAMPLES['code'], 'state': 'wrong-state'},
                    )
                    self.assertEqual(wrong_state.status_code, 400)
                    self.assertEqual(wrong_state.text, CALLBACK_REFUSED_TEXT)
                    valid = client.post(
                        callback_url,
                        headers={'Origin': 'null'},
                        data={'code': SAMPLES['code'], 'state': form['state']},
                    )
                self.assertEqual(valid.status_code, 303)
                self.assertEqual(
                    valid.headers['location'],
                    f'{controller.origin}/daemon/connect?request={SAMPLES["registration_request_id"]}',
                )
                self.assertEqual(valid.content, b'')

                code, stdout, stderr = process.finish()
                self.assertEqual(code, 0, stderr)
                self.assertIn('connected', stdout)
                self.assertEqual(len(controller.token_requests), 1)
                token_form = controller.token_requests[0]
                self.assertEqual(token_form['grant_type'], 'authorization_code')
                self.assertEqual(token_form['client_id'], 'agent-daemon')
                self.assertEqual(token_form['code'], SAMPLES['code'])
                self.assertEqual(token_form['redirect_uri'], callback_url)
                self.assertEqual(
                    _pkce_challenge(token_form['code_verifier']),
                    form['code_challenge'],
                )
                token_bindings = {
                    'code': token_form['code'],
                    'redirect_uri': token_form['redirect_uri'],
                    'code_verifier': token_form['code_verifier'],
                }
                expected_token_form = {
                    key: _substitute(value, token_bindings) for key, value in token_step['request']['form'].items()
                }
                self.assertEqual(token_form, expected_token_form)
                self.assertRegex(token_form['code_verifier'], r'^[A-Za-z0-9._~-]{43,128}$')
                self.assertNotIn(token_form['code_verifier'], stdout + stderr)
                self.assertNotIn(form['state'], stdout + stderr)
                for secret in _SECRET_TOKENS:
                    self.assertNotIn(secret, stdout + stderr)
                state = json.loads(paths.state.read_text(encoding='utf-8'))
                self.assertEqual(set(state), {'server_origin', 'device_id', 'registration'})
                self.assertEqual(state['server_origin'], controller.origin)
                self.assertEqual(state['device_id'], device_id)
                expected_registration = {
                    'controller_id': SAMPLES['controller_id'],
                    'account_ref': SAMPLES['account_ref'],
                    'device_id': device_id,
                    'device_epoch': 8,
                    'access_token': SAMPLES['access_token'],
                    'token_type': 'Bearer',
                    'expires_at': '2027-01-22T01:00:21.000Z',
                }
                self.assertEqual(state['registration'], expected_registration)
                self._assert_permissions(paths)
            finally:
                process.kill()

    def test_cancel_callback_returns_303_without_exchanging_a_token(self) -> None:
        fixture = load_fixture('registration-denied.json')
        with FakeController() as controller:
            process = self._start_connect(controller.origin, profile='cancel')
            try:
                start_url = process.wait_for_start_url()
                self.assertIsNotNone(start_url)
                parser, _page = self._start_form(start_url)
                form = parser.inputs
                callback_url = form['redirect_uri']
                with httpx.Client(trust_env=False, follow_redirects=False, timeout=2.0) as client:
                    wrong = client.post(
                        callback_url,
                        data={'error': 'access_denied', 'state': 'wrong'},
                    )
                    self.assertEqual(wrong.status_code, 400)
                    valid = client.post(
                        callback_url,
                        headers={'Origin': controller.origin},
                        data={'error': 'access_denied', 'state': form['state']},
                    )
                self.assertEqual(valid.status_code, 303)
                self.assertEqual(
                    valid.headers['location'],
                    f'{controller.origin}/daemon/connect?request={SAMPLES["registration_request_id"]}',
                )
                code, stdout, stderr = process.finish()
                self.assertEqual(code, 0, stderr)
                self.assertIn('cancelled', stdout)
                self.assertEqual(controller.token_requests, [])
                self.assertEqual(len(controller.prepare_requests), 1)
                fixture_prepare = next(step for step in fixture['steps'] if step['id'] == 'prepare')['request']['json']
                self.assertEqual(
                    set(controller.prepare_requests[0]),
                    set(fixture_prepare),
                )
                paths = profile_paths('cancel', home=self.home)
                state = json.loads(paths.state.read_text(encoding='utf-8'))
                self.assertEqual(set(state), {'server_origin', 'device_id'})
                self.assertEqual(state['server_origin'], controller.origin)
                self.assertNotIn('registration', state)
                self.assertNotIn(form['state'], stdout + stderr)
                self._assert_permissions(paths)
            finally:
                process.kill()

    def test_not_ready_scene_sends_ledger_unavailable_and_scenes_reset(self) -> None:
        fixture = load_fixture('registration-denied.json')
        not_ready_step = next(step for step in fixture['steps'] if step['id'] == 'not-ready')
        scene_result = self._run_cli('scene', 'not-ready', '--profile', 'notready')
        self.assertEqual(scene_result.returncode, 0, scene_result.stderr)
        self.assertEqual(scene_result.stdout.strip(), 'current: not-ready')
        paths = profile_paths('notready', home=self.home)
        self.assertEqual(paths.scene.read_text(encoding='utf-8'), 'not-ready')
        self._assert_permissions(paths)
        listed = self._run_cli('scene', '--profile', 'notready')
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn('normal', listed.stdout)
        self.assertIn('not-ready', listed.stdout)
        self.assertIn('current: not-ready', listed.stdout)

        with FakeController() as controller:
            controller.prepare_error = (422, {'error': {'code': 'preflight_not_ready', 'retryable': False}})
            result = self._run_cli('connect', '--server', controller.origin, '--profile', 'notready')
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('Start URL:', result.stdout)
            self.assertIn('preflight_not_ready', result.stderr)
            self.assertEqual(len(controller.prepare_requests), 1)
            sent = controller.prepare_requests[0]
            expected = not_ready_step['request']['json']
            self.assertEqual(set(sent), set(expected))
            self.assertEqual(sent['intent'], expected['intent'])
            self.assertEqual(sent['login_method'], expected['login_method'])
            self.assertEqual(sent['isolation'], expected['isolation'])
            self.assertEqual(sent['device_name'], '모의 · notready')
            self.assertRegex(sent['observed_at'], _TIME_PATTERN)
            self.assertEqual(UUID(sent['device_id']).version, 4)
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertEqual(state['device_id'], sent['device_id'])
            self.assertEqual(state['server_origin'], controller.origin)
            self.assertNotIn('registration', state)
            self._assert_permissions(paths)

        invalid_scene = self._run_cli('scene', 'unsupported', '--profile', 'notready')
        self.assertNotEqual(invalid_scene.returncode, 0)
        reset = self._run_cli('reset', '--profile', 'notready')
        self.assertEqual(reset.returncode, 0, reset.stderr)
        self.assertFalse(paths.state.exists())
        self.assertFalse(paths.scene.exists())
        after_reset = self._run_cli('scene', '--profile', 'notready')
        self.assertIn('current: normal', after_reset.stdout)

    def test_cli_version_and_unsupported_commands_and_origins(self) -> None:
        version = self._run_cli('--version')
        self.assertEqual(version.returncode, 0)
        self.assertEqual(version.stdout, 'mock\n')
        for args in (
            ('run',),
            ('connect', '--server', 'https://qarness.example', '--replace'),
        ):
            with self.subTest(args=args):
                result = self._run_cli(*args)
                self.assertNotEqual(result.returncode, 0)
        invalid = self._run_cli('connect', '--server', 'http://example.com', '--profile', 'invalid')
        self.assertEqual(invalid.returncode, 1)
        self.assertIn('loopback', invalid.stderr)
        self.assertFalse(profile_paths('invalid', home=self.home).directory.exists())

    def _complete_browser_flow(
        self, controller: FakeController, process: _CapturedProcess
    ) -> tuple[dict[str, str], str]:
        start_url = process.wait_for_start_url()
        self.assertIsNotNone(start_url)
        parser, _page = self._start_form(start_url)
        form = parser.inputs
        callback_url = form['redirect_uri']
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=2.0) as client:
            response = client.post(
                callback_url,
                headers={'Origin': controller.origin},
                data={'code': SAMPLES['code'], 'state': form['state']},
            )
        self.assertEqual(response.status_code, 303)
        return form, callback_url

    def test_browser_replace_asks_to_replace_the_current_pc(self) -> None:
        paths = profile_paths('second-pc', home=self.home)
        with FakeController() as controller:
            process = self._start_connect(controller.origin, 'second-pc', '--replace')
            try:
                self._complete_browser_flow(controller, process)
                code, _stdout, stderr = process.finish()
                self.assertEqual(code, 0, stderr)
            finally:
                process.kill()
            prepare = controller.prepare_requests[-1]
            self.assertEqual(prepare['intent'], 'replace')
            self.assertNotIn('known_registration', prepare)
            self.assertNotIn('previous_request_id', prepare)
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertEqual(set(state), {'server_origin', 'device_id', 'registration'})

    def test_intent_options_cannot_be_combined(self) -> None:
        for options in (('--replace', '--resume'), ('--new', '--resume'), ('--new', '--replace')):
            with self.subTest(options=options), FakeController() as controller:
                result = self._run_cli('connect', '--server', controller.origin, *options)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(controller.prepare_requests, [])

    def test_browser_resume_after_token_lost_uses_previous_request_id(self) -> None:
        paths = profile_paths('browser-lost', home=self.home)
        with FakeController() as controller:
            write_scene(paths, 'token-lost')
            process = self._start_connect(controller.origin, 'browser-lost')
            try:
                form, _callback_url = self._complete_browser_flow(controller, process)
                code, stdout, stderr = process.finish()
                self.assertEqual(code, 1)
                self.assertIn('token response was lost', stderr)
                self.assertNotIn(SAMPLES['access_token'], stdout + stderr)
                self.assertNotIn(form['state'], stdout + stderr)
            finally:
                process.kill()
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertEqual(state['previous_request_id'], SAMPLES['registration_request_id'])
            self.assertNotIn('registration', state)

            write_scene(paths, 'normal')
            controller.token_responses = [(200, lambda c: c.token_response())]
            process = self._start_connect(controller.origin, 'browser-lost', '--resume')
            try:
                form, _callback_url = self._complete_browser_flow(controller, process)
                code, stdout, stderr = process.finish()
                self.assertEqual(code, 0, stderr)
                self.assertIn('connected', stdout)
            finally:
                process.kill()
            prepare = controller.prepare_requests[-1]
            self.assertEqual(prepare['intent'], 'resume')
            self.assertEqual(prepare['login_method'], 'browser')
            self.assertEqual(prepare['previous_request_id'], SAMPLES['registration_request_id'])
            self.assertNotIn('known_registration', prepare)
            token_form = controller.token_requests[-1]
            self.assertEqual(token_form['grant_type'], 'authorization_code')
            self.assertEqual(token_form['code'], SAMPLES['code'])
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertEqual(set(state), {'server_origin', 'device_id', 'registration'})
            self.assertEqual(state['registration']['device_epoch'], 8)

    def test_browser_connect_over_a_registration_resumes_and_explains_a_cancellation(self) -> None:
        paths = profile_paths('browser-default', home=self.home)
        with FakeController() as controller:
            write_state(
                paths,
                {
                    'server_origin': controller.origin,
                    'device_id': '99999999-9999-4999-8999-999999999999',
                    'registration': {
                        'controller_id': SAMPLES['controller_id'],
                        'account_ref': SAMPLES['account_ref'],
                        'device_id': '99999999-9999-4999-8999-999999999999',
                        'device_epoch': 8,
                        'access_token': 'old-token',
                        'token_type': 'Bearer',
                        'expires_at': '2027-01-22T01:00:21.000Z',
                    },
                },
            )
            process = self._start_connect(controller.origin, 'browser-default')
            try:
                start_url = process.wait_for_start_url()
                self.assertIsNotNone(start_url)
                parser, page = self._start_form(start_url)
                self.assertNotIn('old-token', page)
                with httpx.Client(trust_env=False, follow_redirects=False, timeout=2.0) as client:
                    cancelled = client.post(
                        parser.inputs['redirect_uri'],
                        headers={'Origin': controller.origin},
                        data={'error': 'access_denied', 'state': parser.inputs['state']},
                    )
                self.assertEqual(cancelled.status_code, 303)
                code, stdout, stderr = process.finish()
                self.assertEqual(code, 0, stderr)
                self.assertIn('cancelled', stdout)
                self.assertIn('run connect --new', stderr)
                self.assertNotIn('old-token', stdout + stderr)
            finally:
                process.kill()
            self.assertEqual(controller.prepare_requests[-1]['intent'], 'resume')
            self.assertEqual(controller.prepare_headers[-1], {'Authorization': 'Bearer old-token'})

    def test_browser_resume_with_registration_uses_known_registration(self) -> None:
        paths = profile_paths('browser-resume', home=self.home)
        device_id = '22222222-2222-4222-8222-222222222222'
        with FakeController() as controller:
            write_state(
                paths,
                {
                    'server_origin': controller.origin,
                    'device_id': device_id,
                    'registration': {
                        'controller_id': SAMPLES['controller_id'],
                        'account_ref': SAMPLES['account_ref'],
                        'device_id': device_id,
                        'device_epoch': 8,
                        'access_token': 'old-token',
                        'token_type': 'Bearer',
                        'expires_at': '2027-01-22T01:00:21.000Z',
                    },
                },
            )
            controller.token_responses = [(200, lambda c: c.token_response() | {'access_token': 'resumed-token'})]
            process = self._start_connect(controller.origin, 'browser-resume', '--resume')
            try:
                form, _callback_url = self._complete_browser_flow(controller, process)
                code, stdout, stderr = process.finish()
                self.assertEqual(code, 0, stderr)
                self.assertIn('connected', stdout)
                self.assertNotIn('old-token', stdout + stderr)
                self.assertNotIn('resumed-token', stdout + stderr)
                self.assertNotIn(form['state'], stdout + stderr)
            finally:
                process.kill()
            prepare = controller.prepare_requests[-1]
            self.assertEqual(prepare['intent'], 'resume')
            self.assertEqual(prepare['login_method'], 'browser')
            self.assertEqual(
                prepare['known_registration'],
                {
                    'controller_id': SAMPLES['controller_id'],
                    'account_ref': SAMPLES['account_ref'],
                    'device_epoch': 8,
                },
            )
            self.assertNotIn('previous_request_id', prepare)
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertEqual(state['registration']['access_token'], 'resumed-token')
            self.assertEqual(state['registration']['device_epoch'], 8)

    def test_browser_token_transport_loss_saves_previous_request_id_for_resume(self) -> None:
        paths = profile_paths('browser-transport-lost', home=self.home)
        with FakeController() as controller:
            controller.drop_token_response = True
            process = self._start_connect(controller.origin, 'browser-transport-lost')
            try:
                self._complete_browser_flow(controller, process)
                code, _stdout, stderr = process.finish()
                self.assertEqual(code, 1)
                self.assertIn('token response was lost', stderr)
            finally:
                process.kill()
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertEqual(state['previous_request_id'], SAMPLES['registration_request_id'])
            self.assertNotIn('registration', state)

            controller.drop_token_response = False
            controller.token_responses = [(200, lambda c: c.token_response())]
            process = self._start_connect(controller.origin, 'browser-transport-lost', '--resume')
            try:
                self._complete_browser_flow(controller, process)
                code, stdout, stderr = process.finish()
                self.assertEqual(code, 0, stderr)
                self.assertIn('connected', stdout)
            finally:
                process.kill()
            prepare = controller.prepare_requests[-1]
            self.assertEqual(prepare['intent'], 'resume')
            self.assertEqual(prepare['previous_request_id'], SAMPLES['registration_request_id'])
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertNotIn('previous_request_id', state)
            self.assertEqual(state['registration']['device_epoch'], 8)

    def test_browser_resume_token_loss_keeps_the_registration(self) -> None:
        paths = profile_paths('browser-resume-lost', home=self.home)
        device_id = '66666666-6666-4666-8666-666666666666'
        with FakeController() as controller:
            state = {
                'server_origin': controller.origin,
                'device_id': device_id,
                'registration': {
                    'controller_id': SAMPLES['controller_id'],
                    'account_ref': SAMPLES['account_ref'],
                    'device_id': device_id,
                    'device_epoch': 8,
                    'access_token': 'old-token',
                    'token_type': 'Bearer',
                    'expires_at': '2027-01-22T01:00:21.000Z',
                },
            }
            write_state(paths, state)
            controller.drop_token_response = True
            process = self._start_connect(controller.origin, 'browser-resume-lost', '--resume')
            try:
                self._complete_browser_flow(controller, process)
                code, _stdout, stderr = process.finish()
                self.assertEqual(code, 1)
                self.assertIn('token response was lost', stderr)
            finally:
                process.kill()
            self.assertEqual(json.loads(paths.state.read_text(encoding='utf-8')), state)

    def test_browser_resume_revoked_clears_the_stored_registration(self) -> None:
        paths = profile_paths('browser-revoked', home=self.home)
        device_id = '44444444-4444-4444-8444-444444444444'
        with FakeController() as controller:
            write_state(
                paths,
                {
                    'server_origin': controller.origin,
                    'device_id': device_id,
                    'registration': {
                        'controller_id': SAMPLES['controller_id'],
                        'account_ref': SAMPLES['account_ref'],
                        'device_id': device_id,
                        'device_epoch': 8,
                        'access_token': 'old-token',
                        'token_type': 'Bearer',
                        'expires_at': '2027-01-22T01:00:21.000Z',
                    },
                },
            )
            controller.token_responses = [(400, {'error': 'revoked'})]
            process = self._start_connect(controller.origin, 'browser-revoked', '--resume')
            try:
                self._complete_browser_flow(controller, process)
                code, _stdout, stderr = process.finish()
                self.assertEqual(code, 1)
                self.assertIn('revoked', stderr)
            finally:
                process.kill()
            state_text = paths.state.read_text(encoding='utf-8')
            state = json.loads(state_text)
            self.assertNotIn('registration', state)
            self.assertNotIn('old-token', state_text)

    def test_origin_rules(self) -> None:
        self.assertEqual(normalize_origin('https://qarness.example/'), 'https://qarness.example')
        self.assertEqual(normalize_origin('https://qarness.example:443/'), 'https://qarness.example')
        self.assertEqual(normalize_origin('https://qarness.example:443'), 'https://qarness.example')
        self.assertEqual(normalize_origin('http://127.0.0.1:8080'), 'http://127.0.0.1:8080')
        self.assertEqual(normalize_origin('http://127.0.0.1:80'), 'http://127.0.0.1')
        self.assertEqual(normalize_origin('http://localhost:8080/'), 'http://localhost:8080')
        self.assertEqual(normalize_origin('http://localhost:80/'), 'http://localhost')
        self.assertEqual(normalize_origin('http://[::1]:8080'), 'http://[::1]:8080')
        for rejected in (
            'http://example.com',
            'ftp://qarness.example',
            'https://qarness.example/path',
            'https://user:pass@qarness.example',
            'https://qarness.example?query=1',
        ):
            with self.subTest(value=rejected):
                with self.assertRaises(MockDaemonError):
                    normalize_origin(rejected)

    def test_profile_lock_blocks_second_connect_but_scene_can_change(self) -> None:
        paths = profile_paths('locked', home=self.home)
        with FakeController() as controller, ProfileLock(paths):
            result = self._run_cli('connect', '--server', controller.origin, '--profile', 'locked')
            self.assertEqual(result.returncode, 1)
            self.assertIn('already in use', result.stderr)
            self.assertEqual(controller.prepare_requests, [])
            scene = self._run_cli('scene', 'not-ready', '--profile', 'locked')
            self.assertEqual(scene.returncode, 0, scene.stderr)
            self.assertEqual(paths.scene.read_text(encoding='utf-8'), 'not-ready')


if __name__ == '__main__':
    unittest.main()
