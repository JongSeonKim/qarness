import contextlib
import io
import json
import stat
import tempfile
import unittest

from pathlib import Path
from typing import Any

from fake_controller import DEVICE_SAMPLES, SAMPLES, FakeController, load_fixture
from qarness_mock_daemon.connect import connect
from qarness_mock_daemon.constants import DEVICE_CODE_GRANT_TYPE
from qarness_mock_daemon.errors import MockDaemonError
from qarness_mock_daemon.state import profile_paths, write_scene, write_state


class DeviceCodeConnectTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.home = Path(self._temp.name)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def _connect(
        self,
        controller: FakeController,
        profile: str,
        *,
        device_code: bool = False,
        resume: bool = False,
        sleeps: list[float] | None = None,
    ) -> tuple[str, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = connect(
                server=controller.origin,
                profile=profile,
                home=self.home,
                open_browser=False,
                device_code=device_code,
                resume=resume,
                sleep=(sleeps.append if sleeps is not None else lambda _seconds: None),
            )
        return result.outcome, output.getvalue()

    def test_device_code_connect_follows_the_example_and_hides_the_device_code(self) -> None:
        fixture = load_fixture('registration-device-code.json')
        steps = {step['id']: step for step in fixture['steps']}
        sleeps: list[float] = []
        with FakeController() as controller:
            controller.device_interval = 5
            controller.device_expires_in = 299
            controller.device_value = DEVICE_SAMPLES['device_code']
            controller.user_code_value = DEVICE_SAMPLES['user_code']
            controller.verification_uri_value = DEVICE_SAMPLES['verification_uri']
            controller.token_responses = [
                (400, {'error': 'authorization_pending'}),
                (400, {'error': 'slow_down'}),
                (200, lambda c: c.token_response()),
            ]
            outcome, output = self._connect(controller, 'device-example', device_code=True, sleeps=sleeps)
            self.assertEqual(outcome, 'connected')
            self.assertEqual(sleeps, [5, 5, 10])
            self.assertIn(f'User code: {DEVICE_SAMPLES["user_code"]}', output)
            self.assertIn(f'Verification URI: {DEVICE_SAMPLES["verification_uri"]}', output)
            self.assertNotIn(DEVICE_SAMPLES['device_code'], output)
            self.assertNotIn(SAMPLES['access_token'], output)

            prepare = controller.prepare_requests[0]
            prepare_fixture = steps['prepare']['request']['json']
            self.assertEqual(set(prepare), set(prepare_fixture))
            self.assertEqual(prepare['intent'], 'register')
            self.assertEqual(prepare['login_method'], 'device_code')
            self.assertEqual(prepare['isolation'], prepare_fixture['isolation'])
            self.assertEqual(prepare['device_name'], '모의 · device-example')

            device_form = controller.device_requests[0]
            expected_device_form = {
                key: value.replace('${registration_request_id}', SAMPLES['registration_request_id'])
                for key, value in steps['device']['request']['form'].items()
            }
            self.assertEqual(device_form, expected_device_form)

            self.assertEqual(len(controller.token_requests), 3)
            expected_token_form = {
                key: value.replace('${device_code}', DEVICE_SAMPLES['device_code'])
                for key, value in steps['pending']['request']['form'].items()
            }
            for token_form in controller.token_requests:
                self.assertEqual(token_form, expected_token_form)
                self.assertEqual(token_form['grant_type'], DEVICE_CODE_GRANT_TYPE)

            paths = profile_paths('device-example', home=self.home)
            state_text = paths.state.read_text(encoding='utf-8')
            state = json.loads(state_text)
            self.assertEqual(state['server_origin'], controller.origin)
            self.assertEqual(state['device_id'], prepare['device_id'])
            self.assertNotIn('previous_request_id', state)
            self.assertNotIn(DEVICE_SAMPLES['device_code'], state_text)
            self.assertNotIn(DEVICE_SAMPLES['user_code'], state_text)
            registration = state['registration']
            self.assertEqual(registration['device_id'], prepare['device_id'])
            self.assertEqual(registration['device_epoch'], 8)
            self.assertEqual(registration['access_token'], SAMPLES['access_token'])
            self.assertEqual(registration['token_type'], 'Bearer')
            self.assertEqual(stat.S_IMODE(paths.state.stat().st_mode), 0o600)

    def test_connect_chooses_the_intent_from_the_stored_login(self) -> None:
        stored_registration = {
            'controller_id': SAMPLES['controller_id'],
            'account_ref': SAMPLES['account_ref'],
            'device_id': '77777777-7777-4777-8777-777777777777',
            'device_epoch': 8,
            'access_token': 'stored-token',
            'token_type': 'Bearer',
            'expires_at': '2027-01-22T01:00:21.000Z',
        }
        known = {key: stored_registration[key] for key in ('controller_id', 'account_ref', 'device_epoch')}
        resumed_step = next(
            step for step in load_fixture('registration-resume.json')['steps'] if step['id'] == 'resume-expired'
        )
        credential = {
            'Authorization': resumed_step['request']['authorization'].replace('${resumed_token}', 'stored-token')
        }
        registered: dict[str, Any] = {'registration': stored_registration}
        unfinished: dict[str, Any] = {'previous_request_id': 'register-request'}
        cases: tuple[tuple[str, dict[str, Any], dict[str, bool], str, dict[str, Any], dict[str, str]], ...] = (
            ('nothing-stored', {}, {}, 'register', {}, {}),
            ('registered', registered, {}, 'resume', {'known_registration': known}, credential),
            ('unfinished', unfinished, {}, 'resume', {'previous_request_id': 'register-request'}, {}),
            ('new-over-registration', registered, {'new': True}, 'register', {}, {}),
            ('new-over-unfinished', unfinished, {'new': True}, 'register', {}, {}),
            ('replace-over-registration', registered, {'replace': True}, 'replace', {}, {}),
            (
                'other-server',
                registered | {'server_origin': 'https://other.example'},
                {},
                'register',
                {},
                {},
            ),
        )
        for name, stored, options, intent, reference, header in cases:
            paths = profile_paths(name, home=self.home)
            with self.subTest(name=name), FakeController() as controller:
                write_state(
                    paths,
                    {'server_origin': controller.origin, 'device_id': stored_registration['device_id'], **stored},
                )
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    result = connect(
                        server=controller.origin,
                        profile=name,
                        home=self.home,
                        open_browser=False,
                        device_code=True,
                        sleep=lambda _seconds: None,
                        **options,
                    )
                self.assertEqual(result.outcome, 'connected')
                prepare = controller.prepare_requests[-1]
                self.assertEqual(prepare['intent'], intent)
                sent = {key: prepare[key] for key in ('known_registration', 'previous_request_id') if key in prepare}
                self.assertEqual(sent, reference)
                self.assertEqual(controller.prepare_headers[-1], header)
                self.assertNotIn('stored-token', output.getvalue() + json.dumps(prepare))

    def test_resume_without_a_server_registration_points_to_new(self) -> None:
        stored = {
            'registration': {
                'controller_id': SAMPLES['controller_id'],
                'account_ref': SAMPLES['account_ref'],
                'device_id': '88888888-8888-4888-8888-888888888888',
                'device_epoch': 8,
                'access_token': 'stored-token',
                'token_type': 'Bearer',
                'expires_at': '2027-01-22T01:00:21.000Z',
            }
        }
        for error in ('not_registered', 'revoked'):
            with self.subTest(error=error), FakeController() as controller:
                write_state(profile_paths(error, home=self.home), {'server_origin': controller.origin, **stored})
                controller.token_responses = [(400, {'error': error})]
                with self.assertRaises(MockDaemonError) as raised:
                    self._connect(controller, error, device_code=True)
                self.assertIn('run connect --new', str(raised.exception))

        # The screen that finds no registration can only be closed, which reads as a cancellation.
        for profile, state, hinted in (('closed', stored, True), ('closed-register', {}, False)):
            with self.subTest(profile=profile), FakeController() as controller:
                write_state(profile_paths(profile, home=self.home), {'server_origin': controller.origin, **state})
                controller.token_responses = [(400, {'error': 'access_denied'})]
                with contextlib.redirect_stdout(io.StringIO()):
                    result = connect(
                        server=controller.origin,
                        profile=profile,
                        home=self.home,
                        open_browser=False,
                        device_code=True,
                        sleep=lambda _seconds: None,
                    )
                self.assertEqual(result.outcome, 'cancelled')
                self.assertEqual('run connect --new' in (result.hint or ''), hinted)

    def test_device_code_results_and_errors(self) -> None:
        with FakeController() as controller:
            controller.token_responses = [(400, {'error': 'access_denied'})]
            outcome, _ = self._connect(controller, 'device-cancel', device_code=True)
            self.assertEqual(outcome, 'cancelled')
            state = json.loads(profile_paths('device-cancel', home=self.home).state.read_text(encoding='utf-8'))
            self.assertNotIn('registration', state)

        for name, payload in (
            ('conflict', {'error': 'registration_conflict'}),
            ('expired', {'error': 'expired_token'}),
            ('denied', {'error': 'revoked'}),
        ):
            with self.subTest(name=name), FakeController() as controller:
                controller.token_responses = [(400, payload)]
                with self.assertRaises(MockDaemonError) as raised:
                    self._connect(controller, f'device-{name}', device_code=True)
                self.assertIn(payload['error'], str(raised.exception))
                state = json.loads(profile_paths(f'device-{name}', home=self.home).state.read_text(encoding='utf-8'))
                self.assertNotIn('registration', state)

        with FakeController() as controller:
            controller.device_error = (400, {'error': 'expired_token'})
            with self.assertRaises(MockDaemonError) as raised:
                self._connect(controller, 'device-device-expired', device_code=True)
            self.assertIn('expired_token', str(raised.exception))

    def test_device_code_resume_uses_known_registration_and_replaces_the_credential(self) -> None:
        paths = profile_paths('device-resume', home=self.home)
        device_id = '11111111-1111-4111-8111-111111111111'
        with FakeController() as controller:
            write_state(
                paths,
                {
                    'server_origin': controller.origin,
                    'device_id': device_id,
                    'registration': {
                        'controller_id': DEVICE_SAMPLES['controller_id'],
                        'account_ref': DEVICE_SAMPLES['account_ref'],
                        'device_id': device_id,
                        'device_epoch': 8,
                        'access_token': 'old-token',
                        'token_type': 'Bearer',
                        'expires_at': '2027-01-22T01:00:21.000Z',
                    },
                },
            )
            expected: dict[str, Any] = {
                'controller_id': DEVICE_SAMPLES['controller_id'],
                'account_ref': DEVICE_SAMPLES['account_ref'],
                'device_id': device_id,
                'device_epoch': 8,
                'access_token': 'resumed-token',
                'token_type': 'Bearer',
                'expires_at': '2027-01-22T01:00:21.000Z',
            }
            controller.token_responses = [(200, expected)]
            outcome, output = self._connect(controller, 'device-resume', device_code=True, resume=True)
            self.assertEqual(outcome, 'connected')
            self.assertNotIn('old-token', output)
            self.assertNotIn('resumed-token', output)
            self.assertNotIn(DEVICE_SAMPLES['device_code'], output)
            prepare = controller.prepare_requests[0]
            self.assertEqual(prepare['intent'], 'resume')
            self.assertEqual(prepare['login_method'], 'device_code')
            self.assertEqual(
                prepare['known_registration'],
                {
                    'controller_id': DEVICE_SAMPLES['controller_id'],
                    'account_ref': DEVICE_SAMPLES['account_ref'],
                    'device_epoch': 8,
                },
            )
            self.assertNotIn('previous_request_id', prepare)
            self.assertEqual(
                controller.device_requests[0],
                {
                    'client_id': 'agent-daemon',
                    'registration_request_id': SAMPLES['registration_request_id'],
                },
            )
            self.assertEqual(
                controller.token_requests[0],
                {
                    'grant_type': DEVICE_CODE_GRANT_TYPE,
                    'client_id': 'agent-daemon',
                    'device_code': DEVICE_SAMPLES['device_code'],
                },
            )
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertEqual(state['registration']['access_token'], 'resumed-token')
            self.assertEqual(state['registration']['device_epoch'], 8)
            self.assertEqual(state['device_id'], device_id)
            self.assertEqual(set(state), {'server_origin', 'device_id', 'registration'})

    def test_token_lost_scene_then_resume_uses_the_previous_request_id(self) -> None:
        paths = profile_paths('lost', home=self.home)
        write_scene(paths, 'token-lost')
        with FakeController() as controller:
            controller.token_responses = [(200, lambda c: c.token_response())]
            with self.assertRaises(MockDaemonError) as raised:
                self._connect(controller, 'lost', device_code=True)
            self.assertIn('token response was lost', str(raised.exception))
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertEqual(state['previous_request_id'], SAMPLES['registration_request_id'])
            self.assertNotIn('registration', state)
            self.assertNotIn(SAMPLES['access_token'], paths.state.read_text(encoding='utf-8'))

            write_scene(paths, 'normal')
            controller.token_responses = [(200, lambda c: c.token_response())]
            outcome, output = self._connect(controller, 'lost', device_code=True, resume=True)
            self.assertEqual(outcome, 'connected')
            prepare = controller.prepare_requests[-1]
            self.assertEqual(prepare['intent'], 'resume')
            self.assertEqual(prepare['login_method'], 'device_code')
            self.assertEqual(prepare['previous_request_id'], SAMPLES['registration_request_id'])
            self.assertNotIn('known_registration', prepare)
            self.assertIn('User code:', output)
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertNotIn('previous_request_id', state)
            self.assertEqual(state['registration']['device_epoch'], 8)
            self.assertEqual(state['registration']['access_token'], SAMPLES['access_token'])
            self.assertEqual(stat.S_IMODE(paths.state.stat().st_mode), 0o600)

    def test_token_transport_error_saves_previous_request_id_for_resume(self) -> None:
        paths = profile_paths('transport-lost', home=self.home)
        with FakeController() as controller:
            controller.drop_token_response = True
            with self.assertRaises(MockDaemonError) as raised:
                self._connect(controller, 'transport-lost', device_code=True)
            self.assertIn('token response was lost', str(raised.exception))
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertEqual(state['previous_request_id'], SAMPLES['registration_request_id'])
            self.assertNotIn('registration', state)

            controller.drop_token_response = False
            controller.token_responses = [(200, lambda c: c.token_response())]
            outcome, _ = self._connect(controller, 'transport-lost', device_code=True, resume=True)
            self.assertEqual(outcome, 'connected')
            prepare = controller.prepare_requests[-1]
            self.assertEqual(prepare['intent'], 'resume')
            self.assertEqual(prepare['previous_request_id'], SAMPLES['registration_request_id'])
            state = json.loads(paths.state.read_text(encoding='utf-8'))
            self.assertNotIn('previous_request_id', state)
            self.assertEqual(state['registration']['device_epoch'], 8)

    def test_lost_resume_response_keeps_the_reference_for_the_next_resume(self) -> None:
        registration = {
            'controller_id': SAMPLES['controller_id'],
            'account_ref': SAMPLES['account_ref'],
            'device_id': '55555555-5555-4555-8555-555555555555',
            'device_epoch': 8,
            'access_token': 'old-token',
            'token_type': 'Bearer',
            'expires_at': '2027-01-22T01:00:21.000Z',
        }
        known = {key: registration[key] for key in ('controller_id', 'account_ref', 'device_epoch')}
        references: tuple[tuple[str, dict[str, Any], str, Any], ...] = (
            ('registered', {'registration': registration}, 'known_registration', known),
            ('unregistered', {'previous_request_id': 'register-request'}, 'previous_request_id', 'register-request'),
        )
        for name, stored, field, expected in references:
            for loss in ('scene', 'transport'):
                profile = f'resume-lost-{name}-{loss}'
                paths = profile_paths(profile, home=self.home)
                with self.subTest(reference=name, loss=loss), FakeController() as controller:
                    state = {'server_origin': controller.origin, 'device_id': registration['device_id'], **stored}
                    write_state(paths, state)
                    if loss == 'scene':
                        write_scene(paths, 'token-lost')
                    else:
                        controller.drop_token_response = True
                    with self.assertRaises(MockDaemonError) as raised:
                        self._connect(controller, profile, device_code=True, resume=True)
                    self.assertIn('token response was lost', str(raised.exception))
                    self.assertEqual(json.loads(paths.state.read_text(encoding='utf-8')), state)

                    write_scene(paths, 'normal')
                    controller.drop_token_response = False
                    outcome, _ = self._connect(controller, profile, device_code=True, resume=True)
                    self.assertEqual(outcome, 'connected')
                    prepare = controller.prepare_requests[-1]
                    self.assertEqual(prepare[field], expected)
                    self.assertEqual({'known_registration', 'previous_request_id'} & set(prepare), {field})

    def test_device_polling_waits_retry_after_and_continues(self) -> None:
        sleeps: list[float] = []
        with FakeController() as controller:
            controller.token_responses = [
                (429, {'error': 'rate_limited'}),
                (400, {'error': 'authorization_pending'}),
                (200, lambda c: c.token_response()),
            ]
            controller.token_headers = [{'Retry-After': '7'}]
            outcome, _ = self._connect(controller, 'retry-after', device_code=True, sleeps=sleeps)
            self.assertEqual(outcome, 'connected')
            self.assertEqual(sleeps, [5, 7, 5])
            self.assertEqual(len(controller.token_requests), 3)

    def test_device_polling_expires_without_waiting_past_the_deadline(self) -> None:
        sleeps: list[float] = []
        with FakeController() as controller:
            controller.token_responses = [(429, {'error': 'rate_limited'})]
            controller.token_headers = [{'Retry-After': '900'}]
            with self.assertRaises(MockDaemonError) as raised:
                self._connect(controller, 'retry-too-long', device_code=True, sleeps=sleeps)
            self.assertIn('expired', str(raised.exception))
            self.assertEqual(sleeps, [5])
            self.assertEqual(len(controller.token_requests), 1)

    def test_resume_revoked_clears_the_stored_registration(self) -> None:
        paths = profile_paths('revoked', home=self.home)
        device_id = '33333333-3333-4333-8333-333333333333'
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
            with self.assertRaises(MockDaemonError) as raised:
                self._connect(controller, 'revoked', device_code=True, resume=True)
            self.assertIn('revoked', str(raised.exception))
            state_text = paths.state.read_text(encoding='utf-8')
            state = json.loads(state_text)
            self.assertNotIn('registration', state)
            self.assertNotIn('previous_request_id', state)
            self.assertNotIn('old-token', state_text)

    def test_cli_resume_without_a_stored_registration_sends_nothing(self) -> None:
        from qarness_mock_daemon.cli import main

        with FakeController() as controller:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertNotEqual(
                    main([
                        'connect',
                        '--server',
                        controller.origin,
                        '--profile',
                        'missing-resume',
                        '--resume',
                    ]),
                    0,
                )
            self.assertEqual(controller.prepare_requests, [])


if __name__ == '__main__':
    unittest.main()
