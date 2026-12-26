import base64
import json
import tempfile
import threading
import time
import unittest

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self
from unittest.mock import patch

import websockets.sync.server

from fake_controller import FakeController, check_control_request, control_response, load_fixture
from qarness_mock_daemon import constants, control_transport
from qarness_mock_daemon import run as run_module
from qarness_mock_daemon import tasks as task_module
from qarness_mock_daemon.errors import MockDaemonError
from qarness_mock_daemon.run import run
from qarness_mock_daemon.state import Assignments, load_state, profile_paths, write_scene, write_state

_TOKEN = 'secret-device-token'
_OPENING = ['session.hello', 'session.heartbeat', 'tasks.reconcile', 'tasks.claim']
_HELLO_SAMPLES = load_fixture('registration-browser.json')['samples']
_HEARTBEATS = {step['id']: step for step in load_fixture('session-heartbeat.json')['steps']}
_REFUSALS = {step['id']: step for step in load_fixture('session-refused.json')['steps']}
_TASKS = load_fixture('task-start-recovery.json')
_WAKE = {
    step['id']: step
    for step in json.loads(
        json
        .dumps(load_fixture('task-wake.json')['steps'])
        .replace('${session_id}', _HELLO_SAMPLES['session_id'])
        .replace('${account_ref}', 'U1')
    )
}
_REVIEW = {
    step['id']: step
    for step in json.loads(json.dumps(load_fixture('review.json')['steps']).replace('${account_ref}', 'U1'))
}
_RECOVERY = {
    step['id']: step
    for step in json.loads(json.dumps(_TASKS['steps']).replace('${account_ref}', _TASKS['samples']['account_ref']))
}


def _report(provider: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in provider.items() if key not in ('provider', 'observed_at')}


def _example_report(step_id: str, provider: str) -> dict[str, Any]:
    providers = _HEARTBEATS[step_id]['request']['body']['providers']
    return _report(next(item for item in providers if item['provider'] == provider))


def _held(assignment: dict[str, Any], state: str, seq: int) -> dict[str, Any]:
    return {
        'task_id': assignment['task_id'],
        'attempt_id': assignment['attempt_id'],
        'dispatch_gen': assignment['dispatch_gen'],
        'state': state,
        'seq': seq,
        'spec_fingerprint': _RECOVERY['start']['request']['body']['spec_fingerprint'],
    }


def _two_steps(task_id: str) -> dict[str, Any]:
    assignment = _RECOVERY['claim-restore']['response']['body']['assignments'][0]
    return assignment | {'task_id': task_id, 'attempt_id': f'{task_id}-A'}


def _cancel_frame(
    task_id: str,
    *,
    request_id: str = 'cancel-1',
    attempt_id: str | None = None,
    dispatch_gen: int = 1,
) -> dict[str, Any]:
    return {
        'protocol_version': 1,
        'op': 'tasks.cancel',
        'request_id': request_id,
        'device_id': 'D2',
        'device_epoch': 8,
        'session_id': _HELLO_SAMPLES['session_id'],
        'body': {
            'task_id': task_id,
            'attempt_id': attempt_id or f'{task_id}-A',
            'dispatch_gen': dispatch_gen,
        },
    }


def _decision(
    named: dict[str, Any], *, cancel_requested: bool, accepted_result_seq: int | None, **said: object
) -> dict[str, Any]:
    return {
        'task_id': named['task_id'],
        'attempt_id': named['attempt_id'],
        'dispatch_gen': named['dispatch_gen'],
        'start_request_id': 'start',
        'start_decision': 'granted',
        'cancel_requested': cancel_requested,
        'accepted_result_seq': accepted_result_seq,
    } | said


def _registration(origin: str) -> dict[str, Any]:
    return {
        'controller_id': _HELLO_SAMPLES['controller_id'],
        'account_ref': _HELLO_SAMPLES['account_ref'],
        'device_id': 'D2',
        'device_epoch': 8,
        'access_token': _TOKEN,
        'token_type': 'Bearer',
        'expires_at': '2027-01-22T01:00:21.000Z',
    }


class _FakeWebSocketServer:
    def __init__(self, handler: Any | None = None) -> None:
        self.requests: list[dict[str, Any]] = []
        self.authorizations: list[str | None] = []
        self.cancel_replies: list[dict[str, Any]] = []
        self.wake_replies: list[dict[str, Any]] = []
        self.close_codes: list[int | None] = []
        self.handler = handler
        self._lock = threading.Lock()
        self.server = websockets.sync.server.serve(
            self._handle,
            '127.0.0.1',
            0,
            compression=None,
        )
        self.port = self.server.socket.getsockname()[1]
        self.origin = f'ws://127.0.0.1:{self.port}'.replace('ws://', 'http://')
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def _handle(self, connection: Any) -> None:
        authorization = connection.request.headers.get('Authorization')
        try:
            for message in connection:
                payload = json.loads(message)
                if 'ok' in payload:
                    replies = self.wake_replies if payload.get('op') == 'tasks.wake' else self.cancel_replies
                    with self._lock:
                        replies.append(payload)
                    continue
                with self._lock:
                    self.requests.append(payload)
                    self.authorizations.append(authorization)
                check_control_request(payload)
                outcome = self.handler(payload) if self.handler is not None else control_response(payload)
                # A list is sent as written, so that a push can come before the answer.
                if isinstance(outcome, list):
                    frames = outcome
                elif isinstance(outcome, tuple):
                    frames = [outcome[0], *outcome[1]]
                else:
                    frames = [outcome]
                for frame in frames:
                    connection.send(json.dumps(frame))
        except websockets.exceptions.ConnectionClosed:
            pass
        with self._lock:
            self.close_codes.append(connection.protocol.close_code)

    @property
    def http_origin(self) -> str:
        return self.origin

    def close(self) -> None:
        self.server.shutdown()
        self._thread.join(timeout=2.0)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def wait_for(self, predicate: Any, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                snapshot = list(self.requests)
            if predicate(snapshot):
                return True
            time.sleep(0.01)
        return False


class RunTest(unittest.TestCase):
    def setUp(self) -> None:
        self._home = tempfile.TemporaryDirectory()
        self.home = Path(self._home.name)
        self.paths = profile_paths('run', home=self.home)

    def tearDown(self) -> None:
        self._home.cleanup()

    def _write_profile(self, origin: str, *, scene: str = 'normal') -> None:
        write_state(
            self.paths,
            {
                'server_origin': origin,
                'device_id': 'D2',
                'registration': _registration(origin),
            },
        )
        write_scene(self.paths, scene)

    def _run_in_thread(
        self, stop_event: threading.Event, *, transport: str = 'https'
    ) -> tuple[threading.Thread, list[BaseException]]:
        errors: list[BaseException] = []

        def target() -> None:
            try:
                run(profile='run', transport=transport, home=self.home, stop_event=stop_event)
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread, errors

    def _direct_tasks(
        self,
        request: Any,
        *,
        incoming: list[dict[str, Any]] | None = None,
        replies: list[dict[str, Any]] | None = None,
    ) -> tuple[Assignments, Any]:
        paths = profile_paths('direct', home=self.home)
        assignments = Assignments(paths, {}, ['C1', 'U1', 8])
        registration = control_transport._Registration('http://127.0.0.1:1', 'tok', 'D2', 8)
        tasks = task_module._Tasks(
            request,
            registration,
            'S1',
            paths,
            assignments,
            None,
            [] if incoming is None else incoming,
            replies.append if replies is not None else None,
        )
        return assignments, tasks

    def test_accepted_false_keeps_the_connection_and_sends_more_heartbeats_https(self) -> None:
        stop = threading.Event()
        with (
            FakeController() as controller,
            patch.object(constants, 'HEARTBEAT_INTERVAL_SECONDS', 0.05),
            patch.object(constants, 'HTTPS_POLL_SECONDS', 0.2),
        ):
            self._write_profile(controller.origin)
            thread, errors = self._run_in_thread(stop, transport='https')
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with controller._lock:
                    heartbeats = [p for p in controller.control_requests if p['op'] == 'session.heartbeat']
                if len(heartbeats) >= 2:
                    break
                time.sleep(0.02)
            self.assertFalse(thread.is_alive() and errors)
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertGreaterEqual(len([p for p in controller.control_requests if p['op'] == 'session.heartbeat']), 2)
            with controller._lock:
                requests_copy = list(controller.control_requests)
                headers_copy = list(controller.control_headers)
            self.assertEqual([p['op'] for p in requests_copy[:4]], _OPENING)
            self.assertTrue(all(h == {'Authorization': f'Bearer {_TOKEN}'} for h in headers_copy))
            self.assertNotIn(_TOKEN, json.dumps(requests_copy))
            hello = requests_copy[0]
            self.assertEqual(hello['device_id'], 'D2')
            self.assertEqual(hello['device_epoch'], 8)
            self.assertNotIn('session_id', hello)
            self.assertEqual(hello['body']['capabilities'], ['exec', 'review', 'artifacts'])
            self.assertEqual(hello['body']['daemon_version'], '0.1.0+mock')

    def test_accepted_false_keeps_the_connection_and_sends_more_heartbeats_wss(self) -> None:
        stop = threading.Event()
        with (
            _FakeWebSocketServer() as server,
            patch.object(constants, 'HEARTBEAT_INTERVAL_SECONDS', 0.05),
            patch.object(constants, 'RECONCILE_INTERVAL_SECONDS', 0.2),
        ):
            self._write_profile(server.http_origin)
            thread, errors = self._run_in_thread(stop, transport='wss')
            self.assertTrue(
                server.wait_for(
                    lambda requests: len([p for p in requests if p['op'] == 'session.heartbeat']) >= 2,
                    timeout=5.0,
                )
            )
            self.assertEqual(errors, [])
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            with server._lock:
                requests_copy = list(server.requests)
                authorizations = list(server.authorizations)
            self.assertEqual([p['op'] for p in requests_copy[:4]], _OPENING)
            self.assertEqual(requests_copy[0]['body']['capabilities'], ['exec', 'review', 'artifacts', 'wake'])
            self.assertTrue(all(a == f'Bearer {_TOKEN}' for a in authorizations))
            self.assertNotIn(_TOKEN, json.dumps(requests_copy))

    def test_the_task_wake_example_claims_at_once_as_written(self) -> None:
        claims: list[dict[str, Any]] = []

        def handler(payload: dict[str, Any]) -> Any:
            answer = control_response(payload)
            if payload['op'] != 'tasks.claim':
                return answer
            claims.append(payload)
            if len(claims) == 1:
                return answer, [_WAKE['wake']['request']]
            if len(claims) == 2:
                answer['body'] = _WAKE['claim-after-wake']['response']['body']
            return answer

        stop = threading.Event()
        with _FakeWebSocketServer(handler) as server:
            self._write_profile(server.http_origin)
            thread, errors = self._run_in_thread(stop, transport='wss')
            self.assertTrue(
                server.wait_for(lambda requests: any(p['op'] == 'tasks.start' for p in requests)), 'no start'
            )
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])

        hello = server.requests[0]
        self.assertEqual(hello['body']['capabilities'], _WAKE['hello']['request']['body']['capabilities'])
        self.assertEqual(server.wake_replies, [_WAKE['wake']['response']])
        self.assertEqual(claims[1]['body'], _WAKE['claim-after-wake']['request']['body'])
        started = next(p['body'] for p in server.requests if p['op'] == 'tasks.start')
        self.assertEqual(started['task_id'], 'T1')

    def test_a_wake_that_arrives_before_a_claim_is_answered_is_claimed_for_next(self) -> None:
        claims: list[dict[str, Any]] = []

        def handler(payload: dict[str, Any]) -> Any:
            answer = control_response(payload)
            if payload['op'] != 'tasks.claim':
                return answer
            claims.append(payload)
            return [_WAKE['wake']['request'], answer] if len(claims) == 1 else answer

        stop = threading.Event()
        with _FakeWebSocketServer(handler) as server:
            self._write_profile(server.http_origin)
            thread, errors = self._run_in_thread(stop, transport='wss')
            self.assertTrue(server.wait_for(lambda _requests: len(claims) == 2), 'no second claim')
            stop.set()
            thread.join(timeout=3.0)
            self.assertEqual(errors, [])

    def test_wakes_seen_during_a_claim_lead_to_one_claim_after_it(self) -> None:
        claims: list[dict[str, Any]] = []
        replies: list[dict[str, Any]] = []
        incoming: list[dict[str, Any]] = []

        def request(payload: dict[str, Any]) -> dict[str, Any]:
            claims.append(payload['body'])
            if len(claims) == 1:
                incoming.extend([_WAKE['wake']['request'], _WAKE['wake']['request'] | {'request_id': 'again'}])
            answer = control_response(payload)
            answer['body'] = {'assignments': [], 'missing': []}
            return answer

        _assignments, tasks = self._direct_tasks(request, incoming=incoming, replies=replies)
        tasks.claim_and_start()
        tasks.claim_if_woken()
        tasks.claim_if_woken()

        self.assertEqual(len(claims), 2)
        self.assertEqual([reply['request_id'] for reply in replies], ['wake', 'again'])

    def test_auth_expired_stops_and_keeps_the_profile(self) -> None:
        with FakeController() as controller, patch.object(constants, 'HEARTBEAT_INTERVAL_SECONDS', 0.05):
            controller.control_handler = lambda payload: (
                (
                    200,
                    {
                        'protocol_version': 1,
                        'op': payload['op'],
                        'request_id': payload['request_id'],
                        'device_id': payload['device_id'],
                        'device_epoch': payload['device_epoch'],
                        **({'session_id': payload['session_id']} if 'session_id' in payload else {}),
                        'ok': False,
                        'error': {'code': 'auth_expired', 'retryable': False},
                    },
                )
                if payload['op'] == 'session.heartbeat'
                else (200, control_response(payload))
            )
            self._write_profile(controller.origin)
            with self.assertRaises(MockDaemonError) as raised:
                run(profile='run', transport='https', home=self.home)
            self.assertIn('auth_expired', str(raised.exception))
            state = load_state(self.paths)
            self.assertIn('registration', state)

    def _first_heartbeat(self, scene: str) -> dict[str, Any]:
        stop = threading.Event()
        with FakeController() as controller:
            self._write_profile(controller.origin, scene=scene)
            thread, errors = self._run_in_thread(stop)
            deadline = time.monotonic() + 5
            heartbeats: list[dict[str, Any]] = []
            while not heartbeats and time.monotonic() < deadline:
                time.sleep(0.02)
                with controller._lock:
                    heartbeats = [p for p in controller.control_requests if p['op'] == 'session.heartbeat']
            stop.set()
            thread.join(timeout=3.0)
        self.assertEqual(errors, [])
        return heartbeats[0]['body']

    def test_heartbeats_match_the_example_in_every_scene(self) -> None:
        example = _HEARTBEATS['beat-1']['request']['body']
        normal = self._first_heartbeat('normal')
        self.assertEqual(set(normal), set(example))
        self.assertEqual(normal['isolation'], example['isolation'])
        self.assertEqual(
            [_report(item) for item in normal['providers']], [_report(item) for item in example['providers']]
        )
        self.assertEqual(normal['capacity']['pc']['limit'], example['capacity']['pc']['limit'])

        claude, codex = self._first_heartbeat('review-unsupported')['providers']
        expected = _example_report('beat-review-unavailable', 'codex')
        self.assertEqual([_report(claude), _report(codex)], [expected, expected])

        claude, codex = self._first_heartbeat('login-expired')['providers']
        self.assertEqual(_report(claude), _example_report('beat-login-expired', 'codex'))
        self.assertEqual(_report(codex), _example_report('beat-1', 'codex'))

        for provider in self._first_heartbeat('model-gone')['providers']:
            self.assertEqual(provider['models'], [])

    def test_late_scene_sends_a_sample_a_minute_old(self) -> None:
        body = self._first_heartbeat('late')
        observed = [body['observed_at'], body['isolation_observed_at']]
        observed += [provider['observed_at'] for provider in body['providers']]
        for text in observed:
            age = datetime.now(UTC) - datetime.fromisoformat(text)
            self.assertGreaterEqual(age.total_seconds(), 60)

    def test_silent_scene_drops_the_connection_once_and_comes_back(self) -> None:
        stop = threading.Event()
        with (
            _FakeWebSocketServer() as server,
            patch.object(constants, 'HEARTBEAT_INTERVAL_SECONDS', 0.05),
            patch.object(constants, 'SILENCE_SECONDS', 0.1),
        ):
            self._write_profile(server.http_origin, scene='silent')
            thread, errors = self._run_in_thread(stop, transport='wss')
            self.assertTrue(
                server.wait_for(lambda requests: [p['op'] for p in requests].count('session.heartbeat') >= 2)
            )
            stop.set()
            thread.join(timeout=3.0)
            self.assertTrue(server.wait_for(lambda _requests: len(server.close_codes) == 2))
            ops = [p['op'] for p in server.requests]
        self.assertEqual(errors, [])
        self.assertEqual(ops.count('session.hello'), 2)
        self.assertEqual(server.close_codes, [1006, 1000])

    def test_refused_session_and_expired_credential_follow_the_example(self) -> None:
        refusals = [_REFUSALS['old-session']['response']['error'], _REFUSALS['expired']['response']['error']]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            if payload['op'] != 'session.heartbeat':
                return 200, control_response(payload)
            answer = {key: value for key, value in control_response(payload).items() if key != 'body'}
            return 200, answer | {'ok': False, 'error': refusals.pop(0)}

        with FakeController() as controller, patch.object(constants, 'WS_RECONNECT_SECONDS', (0.01,)):
            controller.control_handler = handler
            self._write_profile(controller.origin)
            with self.assertRaises(MockDaemonError) as raised:
                run(profile='run', transport='https', home=self.home)
            ops = [p['op'] for p in controller.control_requests]
        self.assertIn('auth_expired', str(raised.exception))
        self.assertEqual(ops.count('session.hello'), 2)
        self.assertEqual(refusals, [])

    def test_old_protocol_scene_fails_with_incompatible_version(self) -> None:
        with FakeController() as controller:
            self._write_profile(controller.origin, scene='old-protocol')
            with self.assertRaises(MockDaemonError) as raised:
                run(profile='run', transport='https', home=self.home)
            self.assertIn('incompatible_version', str(raised.exception))
            with controller._lock:
                hello = controller.control_requests[0]
            self.assertEqual(hello['op'], 'session.hello')
            self.assertEqual(hello['protocol_version'], 0)

    def test_stale_epoch_clears_the_stored_registration(self) -> None:
        with FakeController() as controller:
            controller.control_handler = lambda payload: (
                200,
                {
                    'protocol_version': 1,
                    'op': payload['op'],
                    'request_id': payload['request_id'],
                    'device_id': payload['device_id'],
                    'device_epoch': payload['device_epoch'],
                    'ok': False,
                    'error': {'code': 'stale_epoch', 'retryable': False},
                },
            )
            self._write_profile(controller.origin)
            with self.assertRaises(MockDaemonError) as raised:
                run(profile='run', transport='https', home=self.home)
            self.assertIn('stale_epoch', str(raised.exception))
            state = load_state(self.paths)
            self.assertNotIn('registration', state)

    def _requests(self, controller: FakeController, op: str, wanted: int) -> list[dict[str, Any]]:
        stop = threading.Event()
        thread, errors = self._run_in_thread(stop)
        deadline = time.monotonic() + 5
        found: list[dict[str, Any]] = []
        while time.monotonic() < deadline and len(found) < wanted:
            time.sleep(0.02)
            with controller._lock:
                found = [p for p in controller.control_requests if p['op'] == op]
        stop.set()
        thread.join(timeout=3.0)
        self.assertEqual(errors, [])
        self.assertGreaterEqual(len(found), wanted)
        return found

    def test_claim_lost_scene_recovers_the_assignment_and_takes_no_more(self) -> None:
        lost, restore, start = _RECOVERY['claim-lost'], _RECOVERY['claim-restore'], _RECOVERY['start']['request']
        assignment = restore['response']['body']['assignments'][0]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and not payload['body']['held_task_ids']:
                answer['body'] = restore['response']['body']
            return 200, answer

        with FakeController() as controller, patch.object(constants, 'HTTPS_POLL_SECONDS', 0.1):
            controller.control_handler = handler
            self._write_profile(controller.origin, scene='claim-lost')
            first, second, third = self._requests(controller, 'tasks.claim', 3)[:3]
            starts = [p for p in controller.control_requests if p['op'] == 'tasks.start']
            controller.control_requests.clear()
            restarted = self._requests(controller, 'tasks.claim', 1)[0]

        self.assertEqual(first['body'], lost['request']['body'])
        self.assertEqual(second['body'], restore['request']['body'])
        self.assertEqual([p['body'] for p in starts], [start['body']])
        holding = {
            'limit': 1,
            'held_task_ids': [assignment['task_id']],
            'held': [_held(assignment, 'running', 3)],
        }
        self.assertEqual(third['body'], holding)
        self.assertEqual(restarted['body'], holding)

    def test_grant_lost_scene_reconnects_and_ends_the_task_without_starting(self) -> None:
        restore, reconcile = _RECOVERY['claim-restore'], _RECOVERY['reconcile-granted']
        offered = [restore['response']['body']]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and offered:
                answer['body'] = offered.pop()
            elif payload['op'] == 'tasks.reconcile' and payload['body']['held']:
                answer['body'] = reconcile['response']['body']
            return 200, answer

        with FakeController() as controller, patch.object(constants, 'WS_RECONNECT_SECONDS', (0.01,)):
            controller.control_handler = handler
            self._write_profile(controller.origin, scene='grant-lost')
            self._requests(controller, 'tasks.result', 1)
            requests = list(controller.control_requests)

        ops = [p['op'] for p in requests]
        recovery = [*_OPENING, 'tasks.start', *_OPENING[:3], 'tasks.result']
        self.assertEqual(ops[: len(recovery)], recovery)
        compared = [p for p in requests if p['op'] == 'tasks.reconcile'][1]
        self.assertEqual(compared['body'], reconcile['request']['body'])
        reported = next(p for p in requests if p['op'] == 'tasks.result')['body']
        expected = _RECOVERY['grant-lost']['request']['body']
        self.assertEqual(reported | {'observed_at': expected['observed_at']}, expected)
        self.assertEqual(ops.count('tasks.start'), 1)

    def test_an_unseen_start_request_is_sent_again_under_the_same_id(self) -> None:
        assignment = _RECOVERY['claim-restore']['response']['body']['assignments'][0]
        unanswered = [True]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and payload['body']['limit']:
                answer['body'] = {'assignments': [assignment], 'missing': []}
            if payload['op'] == 'tasks.start' and unanswered:
                unanswered.clear()
                return 500, {'error': {'code': 'internal', 'retryable': False}}
            return 200, answer

        with FakeController() as controller, patch.object(constants, 'WS_RECONNECT_SECONDS', (0.01,)):
            controller.control_handler = handler
            self._write_profile(controller.origin)
            first, second = self._requests(controller, 'tasks.start', 2)[:2]
            compared = [p for p in controller.control_requests if p['op'] == 'tasks.reconcile']

        self.assertEqual((second['request_id'], second['body']), (first['request_id'], first['body']))
        self.assertEqual(compared[1]['body'], _RECOVERY['reconcile-not-seen']['request']['body'])

    def test_a_refused_start_is_reported_until_the_report_is_answered(self) -> None:
        assignment = _RECOVERY['claim-restore']['response']['body']['assignments'][0]
        unanswered = [True]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and payload['body']['limit'] and unanswered:
                answer['body'] = {'assignments': [assignment], 'missing': []}
            if payload['op'] == 'tasks.start':
                answer['body'] = {'granted': False, 'reason': 'not_permitted'}
            if payload['op'] == 'tasks.result' and unanswered:
                unanswered.clear()
                return 500, {'error': {'code': 'internal', 'retryable': False}}
            return 200, answer

        with FakeController() as controller, patch.object(constants, 'WS_RECONNECT_SECONDS', (0.01,)):
            controller.control_handler = handler
            self._write_profile(controller.origin)
            first, second = self._requests(controller, 'tasks.result', 2)[:2]
            compared = [p for p in controller.control_requests if p['op'] == 'tasks.reconcile']

        self.assertEqual(first['body'], second['body'])
        self.assertEqual(compared[1]['body']['held'], [_held(assignment, 'rejected', 3)])
        body = first['body']
        self.assertEqual(
            (body['state'], body['reason'], body['termination']), ('rejected', 'not_permitted', 'not_started')
        )
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_a_start_of_a_withdrawn_offer_drops_the_task(self) -> None:
        assignment = _RECOVERY['claim-restore']['response']['body']['assignments'][0]
        offered = [assignment]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and offered:
                answer['body'] = {'assignments': [offered.pop()], 'missing': []}
            if payload['op'] == 'tasks.start':
                del answer['body']
                answer |= {'ok': False, 'error': {'code': 'stale_dispatch', 'retryable': False}}
            return 200, answer

        with FakeController() as controller, patch.object(constants, 'HTTPS_POLL_SECONDS', 0.1):
            controller.control_handler = handler
            self._write_profile(controller.origin)
            claim = self._requests(controller, 'tasks.claim', 2)[1]

        self.assertEqual(claim['body'], {'limit': 1, 'held_task_ids': [], 'held': []})

    def test_assignments_of_an_earlier_registration_are_dropped(self) -> None:
        assignment = _RECOVERY['claim-restore']['response']['body']['assignments'][0]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and payload['body']['limit']:
                answer['body'] = {'assignments': [assignment], 'missing': []}
            return 200, answer

        with FakeController() as controller:
            controller.control_handler = handler
            self._write_profile(controller.origin)
            self._requests(controller, 'tasks.claim', 1)
            state = load_state(self.paths)
            state['registration']['device_epoch'] = 9
            write_state(self.paths, state)
            controller.control_requests.clear()
            claim = self._requests(controller, 'tasks.claim', 1)[0]

        self.assertEqual(claim['body'], {'limit': 1, 'held_task_ids': [], 'held': []})

    def _work(self, controller: FakeController, tasks: int, *, scene: str = 'normal') -> list[dict[str, Any]]:
        offered = [_two_steps(f'T{number}') for number in range(1, tasks + 1)]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and payload['body']['limit'] and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
            return 200, answer

        controller.control_handler = handler
        self._write_profile(controller.origin, scene=scene)
        self._requests(controller, 'tasks.result', tasks * (2 if scene == 'resend' else 1))
        return list(controller.control_requests)

    def test_each_scene_reports_its_own_end(self) -> None:
        ends = {
            'normal': ('succeeded', 'PASS', ['passed', 'passed'], 'mock-exec'),
            'fail': ('succeeded', 'FAIL', ['passed', 'failed'], 'mock-exec'),
            'blocked': ('succeeded', 'BLOCKED', ['passed', 'blocked'], 'mock-exec'),
            'cli-error': ('failed', None, [], None),
            'model-unconfirmed': ('succeeded', 'PASS', ['passed', 'passed'], None),
            'model-mismatch': ('succeeded', 'PASS', ['passed', 'passed'], 'mock-other'),
        }
        for scene, (state, verdict, statuses, model) in ends.items():
            with (
                self.subTest(scene=scene),
                FakeController() as controller,
                patch.object(constants, 'EXECUTE_SECONDS', 0),
            ):
                requests = self._work(controller, 1, scene=scene)
                started = next(p['body'] for p in requests if p['op'] == 'tasks.progress')
                result = next(p['body'] for p in requests if p['op'] == 'tasks.result')

                self.assertEqual((started['state'], started['seq'], result['seq']), ('running', 3, 4))
                self.assertEqual(result['started_at'], started['started_at'])
                self.assertEqual((result['state'], result['termination']), (state, 'confirmed'))
                self.assertEqual(result['observed_model'], model)
                self.assertEqual(result['model_source'], 'provider_event' if model else 'unconfirmed')
                output = result['output']
                self.assertEqual(output.get('verdict'), verdict)
                self.assertEqual([step['status'] for step in output.get('steps', [])], statuses)
                for text in [output['summary'], *(s['observed'] for s in output['steps'])] if output else []:
                    self.assertTrue(text.startswith('[모의]'), text)
                self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_tasks_follow_one_another_as_slots_free(self) -> None:
        with FakeController() as controller, patch.object(constants, 'EXECUTE_SECONDS', 0.1):
            requests = self._work(controller, 3)

        steps = [
            (p['op'].removeprefix('tasks.'), p['body']['task_id'], p['body'].get('wait_reason'))
            for p in requests
            if p['op'] in ('tasks.start', 'tasks.progress', 'tasks.result')
        ]
        self.assertEqual(
            steps,
            [
                ('start', 'T1', None),
                ('progress', 'T1', None),
                ('progress', 'T2', 'provider_full'),
                ('result', 'T1', None),
                ('start', 'T2', None),
                ('progress', 'T2', None),
                ('progress', 'T3', 'provider_full'),
                ('result', 'T2', None),
                ('start', 'T3', None),
                ('progress', 'T3', None),
                ('result', 'T3', None),
            ],
        )
        limits = [p['body']['limit'] for p in requests if p['op'] == 'tasks.claim' and p['body']['held']]
        self.assertIn(0, limits)

    def test_resend_scene_sends_the_accepted_result_again(self) -> None:
        with FakeController() as controller, patch.object(constants, 'EXECUTE_SECONDS', 0):
            requests = self._work(controller, 1, scene='resend')

        first, second = [p['body'] for p in requests if p['op'] == 'tasks.result']
        self.assertEqual(first, second)

    def test_run_requires_a_stored_registration(self) -> None:
        with self.assertRaises(MockDaemonError):
            run(profile='run', transport='https', home=self.home)

    def test_server_5xx_responses_reconnect_until_success(self) -> None:
        stop = threading.Event()
        attempts = {'hello': 0}

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            if payload['op'] == 'session.hello':
                attempts['hello'] += 1
                if attempts['hello'] == 1:
                    return 500, {'error': {'code': 'internal', 'retryable': False}}
                if attempts['hello'] == 2:
                    return 502, {'error': {'code': 'internal', 'retryable': False}}
            return 200, control_response(payload)

        with (
            FakeController() as controller,
            patch.object(constants, 'WS_RECONNECT_SECONDS', (0.01,)),
            patch.object(constants, 'HEARTBEAT_INTERVAL_SECONDS', 0.05),
        ):
            controller.control_handler = handler
            self._write_profile(controller.origin)
            thread, errors = self._run_in_thread(stop, transport='https')
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with controller._lock:
                    count = len(controller.control_requests)
                if count >= 4:
                    break
                time.sleep(0.02)
            self.assertTrue(thread.is_alive())
            self.assertEqual(errors, [])
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertGreaterEqual(attempts['hello'], 3)

    @staticmethod
    def _stale_reconcile_response(payload: dict[str, Any]) -> dict[str, Any]:
        response: dict[str, Any] = {
            'protocol_version': 1,
            'op': payload['op'],
            'request_id': payload['request_id'],
            'device_id': payload['device_id'],
            'device_epoch': payload['device_epoch'],
            'ok': False,
            'error': {'code': 'stale_session', 'retryable': False},
        }
        if 'session_id' in payload:
            response['session_id'] = payload['session_id']
        return response

    def _assert_stale_reconcile_delays(self, transport: str) -> None:
        stop = threading.Event()
        delays: list[float] = []

        def fake_wait(seconds: float, stop_event: threading.Event | None) -> None:
            delays.append(seconds)
            if len(delays) >= 3:
                stop.set()

        def response(payload: dict[str, Any]) -> dict[str, Any]:
            if payload['op'] == 'tasks.reconcile':
                return self._stale_reconcile_response(payload)
            return control_response(payload)

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            return 200, response(payload)

        with (
            patch.object(run_module, '_wait', fake_wait),
            patch.object(run_module.random, 'uniform', return_value=1.0),
        ):
            if transport == 'https':
                with FakeController() as controller:
                    controller.control_handler = handler
                    self._write_profile(controller.origin)
                    thread, errors = self._run_in_thread(stop, transport='https')
                    thread.join(timeout=5.0)
                    self.assertFalse(thread.is_alive())
                    self.assertEqual(errors, [])
            else:
                with _FakeWebSocketServer(response) as server:
                    self._write_profile(server.http_origin)
                    thread, errors = self._run_in_thread(stop, transport='wss')
                    thread.join(timeout=5.0)
                    self.assertFalse(thread.is_alive())
                    self.assertEqual(errors, [])
        self.assertEqual(delays, [1.0, 2.0, 4.0])

    def test_stale_reconcile_grows_reconnect_delays_https(self) -> None:
        self._assert_stale_reconcile_delays('https')

    def test_stale_reconcile_grows_reconnect_delays_wss(self) -> None:
        self._assert_stale_reconcile_delays('wss')

    def _wait_done(self, controller: FakeController, stop: threading.Event, *, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with controller._lock:
                finishes = len([p for p in controller.control_requests if p['op'] == 'artifacts.finish'])
                fails = len([p for p in controller.control_requests if p['op'] == 'artifacts.fail'])
            try:
                tasks = load_state(self.paths).get('assignments', {}).get('tasks', {})
            except Exception:
                tasks = {}
            if tasks == {} and (finishes + fails) >= 6:
                break
            time.sleep(0.01)
        stop.set()

    def _offer_one(self, controller: FakeController) -> None:
        offered = [_two_steps('T1')]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and payload['body']['limit'] and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
            return 200, answer

        controller.control_handler = handler

    def test_a_task_makes_and_uploads_text_and_png_files_after_its_result(self) -> None:
        with FakeController() as controller, patch.object(constants, 'EXECUTE_SECONDS', 0):
            self._offer_one(controller)
            self._write_profile(controller.origin, scene='normal')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop)
            self._wait_done(controller, stop)
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            with controller._lock:
                requests = list(controller.control_requests)
        result_index = next(i for i, p in enumerate(requests) if p['op'] == 'tasks.result')
        first_begin = next(i for i, p in enumerate(requests) if p['op'] == 'artifacts.begin')
        self.assertLess(result_index, first_begin)
        result = requests[result_index]['body']
        listed = [aid for step in result['output']['steps'] for aid in step['artifact_ids']]
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(len(listed), 6)
        parts: dict[tuple[str, str], bytearray] = {}
        completed: list[tuple[str, bytes]] = []
        for payload in requests:
            body = payload.get('body', {})
            if payload['op'] == 'artifacts.begin':
                parts[body['artifact_id'], body['upload_id']] = bytearray()
            elif payload['op'] == 'artifacts.chunk':
                parts[body['artifact_id'], body['upload_id']].extend(base64.b64decode(body['data_base64']))
            elif payload['op'] == 'artifacts.finish':
                key = (body['artifact_id'], body['upload_id'])
                completed.append((body['artifact_id'], bytes(parts.pop(key))))
        self.assertEqual(sorted(aid for aid, _data in completed), sorted(listed))
        self.assertEqual(parts, {})
        job_spec = _two_steps('T1')['job_spec']
        paths = {item['artifact_id']: item['path'] for item in job_spec['artifacts']}
        for artifact_id, data in completed:
            if paths[artifact_id].endswith('.png'):
                self.assertTrue(data.startswith(bytes.fromhex('89504e470d0a1a0a')))
                self.assertIn(b'IEND', data)
            else:
                self.assertTrue(data.startswith('[모의]'.encode()))
                self.assertIn('모의 결과 · 실제 실행 아님'.encode(), data)
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_file_missing_scene_fails_one_listed_file_and_finishes_the_others(self) -> None:
        with FakeController() as controller, patch.object(constants, 'EXECUTE_SECONDS', 0):
            self._offer_one(controller)
            self._write_profile(controller.origin, scene='file-missing')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop)
            self._wait_done(controller, stop)
            thread.join(timeout=3.0)
            self.assertEqual(errors, [])
            with controller._lock:
                requests = list(controller.control_requests)
        failures = [p for p in requests if p['op'] == 'artifacts.fail']
        self.assertEqual(len(failures), 1)
        failed_id = failures[0]['body']['artifact_id']
        self.assertEqual(failures[0]['body']['reason'], 'file_missing')
        result = next(p for p in requests if p['op'] == 'tasks.result')['body']
        listed = [aid for step in result['output']['steps'] for aid in step['artifact_ids']]
        self.assertIn(failed_id, listed)
        self.assertFalse(any(p['body']['artifact_id'] == failed_id for p in requests if p['op'] == 'artifacts.begin'))
        self.assertEqual(len([p for p in requests if p['op'] == 'artifacts.finish']), 5)
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_upload_cut_scene_starts_a_new_round_from_the_beginning(self) -> None:
        with (
            FakeController() as controller,
            patch.object(constants, 'EXECUTE_SECONDS', 0),
            patch.object(constants, 'WS_RECONNECT_SECONDS', (0.01,)),
        ):
            self._offer_one(controller)
            self._write_profile(controller.origin, scene='upload-cut')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop)
            self._wait_done(controller, stop)
            thread.join(timeout=3.0)
            self.assertEqual(errors, [])
            with controller._lock:
                requests = list(controller.control_requests)
        first = next(p['body']['artifact_id'] for p in requests if p['op'] == 'artifacts.begin')
        begins = [
            p['body']['upload_id']
            for p in requests
            if p['op'] == 'artifacts.begin' and p['body']['artifact_id'] == first
        ]
        self.assertEqual(len(begins), 2)
        self.assertNotEqual(begins[0], begins[1])
        old_chunks = [
            p['body']['index'] for p in requests if p['op'] == 'artifacts.chunk' and p['body']['upload_id'] == begins[0]
        ]
        self.assertEqual(old_chunks, [0])
        self.assertFalse(any(p['body']['upload_id'] == begins[0] for p in requests if p['op'] == 'artifacts.finish'))
        new_chunks = [
            p['body']['index'] for p in requests if p['op'] == 'artifacts.chunk' and p['body']['upload_id'] == begins[1]
        ]
        self.assertEqual(new_chunks, list(range(len(new_chunks))))
        first_size = next(p['body']['size_bytes'] for p in requests if p['op'] == 'artifacts.begin')
        expected_chunks = (first_size + constants.UPLOAD_CHUNK_BYTES - 1) // constants.UPLOAD_CHUNK_BYTES
        self.assertGreater(expected_chunks, 1)
        self.assertEqual(len(new_chunks), expected_chunks)
        self.assertEqual(len([p for p in requests if p['op'] == 'artifacts.finish']), 6)
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def _run_review(
        self, answers: list[dict[str, Any]], *, task_ids: tuple[str, ...] = ('T2',)
    ) -> list[dict[str, Any]]:
        assignment = _REVIEW['claim-review']['response']['body']['assignments'][0]
        offered = [assignment | {'task_id': task_id} for task_id in task_ids]
        read: set[str] = set()

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            # The next review is offered only after the one before it has read its evidence.
            waiting = offered and len(read) == len(task_ids) - len(offered)
            if payload['op'] == 'tasks.claim' and payload['body']['limit'] and waiting:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
            elif payload['op'] == 'artifacts.read':
                read.add(payload['body']['task_id'])
                del answer['error']
                answer.update(answers.pop(0))
            return 200, answer

        with FakeController() as controller, patch.object(constants, 'EXECUTE_SECONDS', 0):
            controller.control_handler = handler
            self._write_profile(controller.origin)
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop)
            self.assertTrue(
                controller.wait_for(
                    lambda requests: any(
                        p['op'] == 'tasks.result' and p['body']['task_id'] == task_ids[-1] for p in requests
                    )
                )
            )
            stop.set()
            thread.join(timeout=3.0)
            self.assertEqual(errors, [])
            self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})
            with controller._lock:
                return list(controller.control_requests)

    def test_a_review_reads_every_piece_of_the_evidence_and_reports_the_review_result(self) -> None:
        whole = _REVIEW['read']['response']['body']
        data = base64.b64decode(whole['data_base64'])
        pieces = [
            whole | {'index': index, 'data_base64': base64.b64encode(part).decode(), 'last': index == 1}
            for index, part in enumerate((data[:40], data[40:]))
        ]
        requests = self._run_review([{'ok': True, 'body': piece} for piece in pieces])
        reads = [p['body'] for p in requests if p['op'] == 'artifacts.read']
        first = _REVIEW['read']['request']['body']
        self.assertEqual(reads, [first, first | {'index': 1}])
        start = next(p['body'] for p in requests if p['op'] == 'tasks.start')
        self.assertEqual(start, _REVIEW['start-review']['request']['body'])
        result = next(p['body'] for p in requests if p['op'] == 'tasks.result')
        expected = _REVIEW['reviewed']['request']['body']
        clock = {key: result[key] for key in ('observed_at', 'started_at')}
        self.assertEqual(result, expected | clock | {'seq': result['seq'], 'stage': 'execute'})

    def test_an_unavailable_read_asks_for_the_same_piece_again(self) -> None:
        unavailable = {'ok': False, 'error': {'code': 'unavailable', 'retryable': True}}
        with patch.object(constants, 'FINISH_RETRY_SECONDS', (0.01,)):
            requests = self._run_review([unavailable, {'ok': True, 'body': _REVIEW['read']['response']['body']}])
        reads = [p for p in requests if p['op'] == 'artifacts.read']
        self.assertEqual(len(reads), 2)
        self.assertEqual(reads[0], reads[1])
        self.assertEqual(len([p for p in requests if p['op'] == 'tasks.result']), 1)

    def test_a_review_without_its_evidence_ends_alone_and_the_next_one_is_taken(self) -> None:
        whole = _REVIEW['read']['response']['body']
        failed = ('failed', 'confirmed', 'evidence_unavailable', {})
        cases = {
            'size differs': ({'ok': True, 'body': whole | {'size_bytes': whole['size_bytes'] + 1}}, failed),
            'evidence_unavailable': ({'ok': False, 'error': _REVIEW['read-denied']['response']['error']}, failed),
            'stale_dispatch': ({'ok': False, 'error': {'code': 'stale_dispatch', 'retryable': False}}, None),
        }
        for name, (answer, expected) in cases.items():
            with self.subTest(name):
                requests = self._run_review([answer, {'ok': True, 'body': whole}], task_ids=('T2', 'T3'))
                results = {p['body']['task_id']: p['body'] for p in requests if p['op'] == 'tasks.result'}
                self.assertEqual(results['T3']['state'], 'succeeded')
                first = results.get('T2')
                said = first and tuple(first[key] for key in ('state', 'termination', 'reason', 'output'))
                self.assertEqual(said, expected)

    def test_finish_unavailable_retries_the_same_request_with_the_configured_delays(self) -> None:
        attempts: dict[str, int] = {}
        finish_requests: list[dict[str, Any]] = []

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'artifacts.finish':
                finish_requests.append(payload)
                artifact_id = payload['body']['artifact_id']
                attempts[artifact_id] = attempts.get(artifact_id, 0) + 1
                if attempts[artifact_id] <= 2:
                    response = {key: value for key, value in answer.items() if key != 'body'}
                    response.update({'ok': False, 'error': {'code': 'unavailable', 'retryable': True}})
                    return 200, response
            return 200, answer

        with (
            FakeController() as controller,
            patch.object(constants, 'EXECUTE_SECONDS', 0),
            patch.object(constants, 'FINISH_RETRY_SECONDS', (0.01, 0.02)),
        ):
            controller.control_handler = handler
            offered = [_two_steps('T1')]

            def offer(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
                status, answer = handler(payload)
                if payload['op'] == 'tasks.claim' and payload['body']['limit'] and offered:
                    answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
                return status, answer

            controller.control_handler = offer
            self._write_profile(controller.origin, scene='normal')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop)
            self._wait_done(controller, stop)
            thread.join(timeout=3.0)
            self.assertEqual(errors, [])
        first = next(iter(attempts))
        first_requests = [p for p in finish_requests if p['body']['artifact_id'] == first]
        self.assertEqual(len(first_requests), 3)
        self.assertEqual({p['request_id'] for p in first_requests}, {first_requests[0]['request_id']})
        self.assertTrue(all(p['body'] == first_requests[0]['body'] for p in first_requests))
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_a_finish_answered_failed_is_not_sent_again(self) -> None:
        failed_once: set[str] = set()
        finish_requests: list[dict[str, Any]] = []

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            if payload['op'] == 'artifacts.finish':
                finish_requests.append(payload)
                artifact_id = payload['body']['artifact_id']
                if payload['body']['artifact_id'] == 's1-1' and artifact_id not in failed_once:
                    failed_once.add(artifact_id)
                    answer['body']['state'] = 'failed'
            return 200, answer

        with FakeController() as controller, patch.object(constants, 'EXECUTE_SECONDS', 0):
            controller.control_handler = handler
            offered = [_two_steps('T1')]

            def offer(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
                status, answer = handler(payload)
                if payload['op'] == 'tasks.claim' and payload['body']['limit'] and offered:
                    answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
                return status, answer

            controller.control_handler = offer
            self._write_profile(controller.origin, scene='normal')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop)
            self._wait_done(controller, stop)
            thread.join(timeout=3.0)
            self.assertEqual(errors, [])
        self.assertEqual(len([p for p in finish_requests if p['body']['artifact_id'] == 's1-1']), 1)
        self.assertEqual(len(finish_requests), 6)
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_a_running_cancel_replies_acknowledges_stops_and_reports_confirmed(self) -> None:
        assignment = _two_steps('T1')
        offered = [assignment]

        def handler(
            payload: dict[str, Any],
        ) -> tuple[int, dict[str, Any]] | tuple[dict[str, Any], list[dict[str, Any]]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and payload['body']['limit'] and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
                return answer
            if payload['op'] == 'tasks.progress' and payload['body'].get('state') == 'running':
                return answer, [_cancel_frame('T1')]
            return answer

        with (
            _FakeWebSocketServer(handler) as server,
            patch.object(constants, 'SLOW_SECONDS', 5),
            patch.object(constants, 'STOP_RESULT_SECONDS', 0.02),
        ):
            self._write_profile(server.http_origin, scene='slow')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop, transport='wss')
            self.assertTrue(
                server.wait_for(
                    lambda requests: (
                        len(server.cancel_replies) >= 1
                        and any(p['op'] == 'tasks.progress' and p['body'].get('state') == 'stopping' for p in requests)
                        and any(p['op'] == 'tasks.result' for p in requests)
                        and len([p for p in requests if p['op'] == 'artifacts.finish']) >= 3
                    )
                )
            )
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            with server._lock:
                requests = list(server.requests)
                cancel_replies = list(server.cancel_replies)

        self.assertEqual(len(cancel_replies), 1)
        reply = cancel_replies[0]
        self.assertEqual(
            (
                reply['protocol_version'],
                reply['op'],
                reply['request_id'],
                reply['device_id'],
                reply['device_epoch'],
                reply['session_id'],
                reply['ok'],
                reply['body'],
            ),
            (1, 'tasks.cancel', 'cancel-1', 'D2', 8, _HELLO_SAMPLES['session_id'], True, {'received': True}),
        )
        running = next(
            p['body'] for p in requests if p['op'] == 'tasks.progress' and p['body'].get('state') == 'running'
        )
        stopping = [p['body'] for p in requests if p['op'] == 'tasks.progress' and p['body'].get('state') == 'stopping']
        self.assertEqual(len(stopping), 1)
        self.assertEqual(
            (stopping[0]['seq'], stopping[0]['stage'], stopping[0]['reason'], stopping[0]['state']),
            (4, 'stop', 'cancel', 'stopping'),
        )
        self.assertEqual(stopping[0]['started_at'], running['started_at'])
        self.assertEqual(stopping[0]['applied_config_version'], 'PF1:3')
        results = [p['body'] for p in requests if p['op'] == 'tasks.result']
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(
            (
                result['seq'],
                result['state'],
                result['stage'],
                result['producer'],
                result['termination'],
                result['reason'],
                result['started_at'],
                result['observed_model'],
                result['model_source'],
                result['applied_config_version'],
            ),
            (
                5,
                'canceled',
                'stop',
                'daemon',
                'confirmed',
                'cancel',
                running['started_at'],
                'mock-exec',
                'provider_event',
                'PF1:3',
            ),
        )
        self.assertEqual([step['status'] for step in result['output']['steps']], ['passed', 'not_run'])
        self.assertEqual(
            [step['artifact_ids'] for step in result['output']['steps']],
            [['s1-1', 's1-2', 's1-t'], []],
        )
        completed = sorted(p['body']['artifact_id'] for p in requests if p['op'] == 'artifacts.finish')
        self.assertEqual(completed, ['s1-1', 's1-2', 's1-t'])
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_a_waiting_cancel_reports_canceled_not_started_without_stopping(self) -> None:
        offered = [_two_steps('T1'), _two_steps('T2')]

        def handler(
            payload: dict[str, Any],
        ) -> tuple[int, dict[str, Any]] | tuple[dict[str, Any], list[dict[str, Any]]]:
            answer = control_response(payload)
            if payload['op'] == 'tasks.claim' and payload['body']['limit'] and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
                return answer
            body = payload.get('body', {})
            if payload['op'] == 'tasks.progress' and body.get('task_id') == 'T2' and body.get('state') == 'waiting':
                return answer, [_cancel_frame('T2', request_id='cancel-waiting')]
            return answer

        with (
            _FakeWebSocketServer(handler) as server,
            patch.object(constants, 'SLOW_SECONDS', 5),
        ):
            self._write_profile(server.http_origin, scene='slow')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop, transport='wss')
            self.assertTrue(
                server.wait_for(
                    lambda requests: (
                        len(server.cancel_replies) >= 1
                        and any(p['op'] == 'tasks.result' and p['body'].get('task_id') == 'T2' for p in requests)
                    )
                )
            )
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            with server._lock:
                requests = list(server.requests)
                cancel_replies = list(server.cancel_replies)

        self.assertEqual(cancel_replies[0]['body'], {'received': True})
        waiting = next(p['body'] for p in requests if p['op'] == 'tasks.progress' and p['body'].get('task_id') == 'T2')
        self.assertEqual((waiting['state'], waiting['wait_reason']), ('waiting', 'provider_full'))
        self.assertFalse(
            any(
                p['op'] == 'tasks.progress'
                and p['body'].get('task_id') == 'T2'
                and p['body'].get('state') == 'stopping'
                for p in requests
            )
        )
        result = next(p['body'] for p in requests if p['op'] == 'tasks.result' and p['body'].get('task_id') == 'T2')
        self.assertEqual(
            (
                result['seq'],
                result['state'],
                result['stage'],
                result['termination'],
                result['reason'],
                result['started_at'],
                result['observed_model'],
                result['model_source'],
                result['applied_config_version'],
                result['output'],
            ),
            (waiting['seq'] + 1, 'canceled', 'prepare', 'not_started', 'cancel', None, None, 'unconfirmed', None, {}),
        )

    def test_stop_unconfirmed_handles_one_cancel_and_confirms_after_the_wait(self) -> None:
        assignment = _two_steps('T1')
        offered = [assignment]
        result_seq: list[int | None] = [None]
        second_sent = [False]

        def handler(
            payload: dict[str, Any],
        ) -> tuple[int, dict[str, Any]] | tuple[dict[str, Any], list[dict[str, Any]]]:
            answer = control_response(payload)
            op = payload['op']
            body = payload.get('body', {})
            if op == 'tasks.claim' and body.get('limit') and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
            elif op == 'tasks.progress' and body.get('state') == 'running':
                return answer, [_cancel_frame('T1', request_id='cancel-1')]
            elif op == 'tasks.result':
                result_seq[0] = body['seq']
                if not second_sent[0]:
                    second_sent[0] = True
                    return answer, [_cancel_frame('T1', request_id='cancel-2')]
            elif op == 'tasks.reconcile':
                updates = body.get('termination_updates', [])
                if updates:
                    answer['body'] = {
                        'decisions': [
                            _decision(
                                update,
                                cancel_requested=True,
                                accepted_result_seq=update['result_seq'],
                                termination_update_accepted=True,
                            )
                            for update in updates
                        ],
                        'missing': [],
                    }
                elif result_seq[0] is not None:
                    answer['body'] = {
                        'decisions': [
                            _decision(held, cancel_requested=True, accepted_result_seq=result_seq[0])
                            for held in body.get('held', [])
                        ],
                        'missing': [],
                    }
            return answer

        with (
            _FakeWebSocketServer(handler) as server,
            patch.object(constants, 'SLOW_SECONDS', 5),
            patch.object(constants, 'STOP_RESULT_SECONDS', 0.02),
            patch.object(constants, 'STOP_UNCONFIRMED_SECONDS', 0.05),
        ):
            self._write_profile(server.http_origin, scene='stop-unconfirmed')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop, transport='wss')
            self.assertTrue(
                server.wait_for(
                    lambda requests: (
                        len(server.cancel_replies) >= 2
                        and any(p['op'] == 'tasks.reconcile' and 'termination_updates' in p['body'] for p in requests)
                    )
                )
            )
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            with server._lock:
                requests = list(server.requests)
                cancel_replies = list(server.cancel_replies)

        self.assertEqual(len(cancel_replies), 2)
        self.assertEqual(cancel_replies[0]['body'], {'received': True})
        self.assertEqual(
            (cancel_replies[1]['request_id'], cancel_replies[1]['body']),
            ('cancel-2', {'received': True, 'status': 'already_terminal'}),
        )
        stopping = [p['body'] for p in requests if p['op'] == 'tasks.progress' and p['body'].get('state') == 'stopping']
        results = [p['body'] for p in requests if p['op'] == 'tasks.result']
        self.assertEqual((len(stopping), len(results)), (1, 1))
        result = results[0]
        self.assertEqual(
            (
                result['seq'],
                result['state'],
                result['termination'],
                result['reason'],
                result['producer'],
                result['observed_model'],
                result['model_source'],
                result['applied_config_version'],
                result['output'],
            ),
            (5, 'canceled', 'unconfirmed', 'cancel', 'daemon', 'mock-exec', 'provider_event', 'PF1:3', {}),
        )
        reconcile = next(
            p['body'] for p in requests if p['op'] == 'tasks.reconcile' and 'termination_updates' in p['body']
        )
        self.assertEqual(reconcile['held_task_ids'], ['T1'])
        self.assertEqual(
            reconcile['termination_updates'],
            [
                {
                    'task_id': 'T1',
                    'attempt_id': 'T1-A',
                    'dispatch_gen': 1,
                    'result_seq': 5,
                    'termination': 'confirmed',
                    'observed_at': reconcile['termination_updates'][0]['observed_at'],
                }
            ],
        )
        self.assertRegex(
            reconcile['termination_updates'][0]['observed_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'
        )
        self.assertGreaterEqual(reconcile['termination_updates'][0]['observed_at'], result['observed_at'])
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_cancel_requested_in_reconcile_stops_a_running_task_over_https(self) -> None:
        assignment = _two_steps('T1')
        offered = [assignment]
        running = [False]
        result_seq: list[int | None] = [None]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            op = payload['op']
            body = payload.get('body', {})
            if op == 'tasks.claim' and body.get('limit') and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
            elif op == 'tasks.progress' and body.get('state') == 'running':
                running[0] = True
            elif op == 'tasks.result':
                result_seq[0] = body['seq']
            elif op == 'tasks.reconcile':
                decisions = []
                for held in body.get('held', []):
                    decision = _decision(
                        held,
                        cancel_requested=True,
                        accepted_result_seq=result_seq[0] if held['state'] == 'canceled' else None,
                    )
                    decisions.append(decision)
                answer['body'] = {'decisions': decisions, 'missing': []}
            return 200, answer

        with (
            FakeController() as controller,
            patch.object(constants, 'SLOW_SECONDS', 5),
            patch.object(constants, 'STOP_RESULT_SECONDS', 0.02),
            patch.object(constants, 'HTTPS_POLL_SECONDS', 0.05),
        ):
            controller.control_handler = handler
            self._write_profile(controller.origin, scene='slow')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop, transport='https')
            self.assertTrue(
                controller.wait_for(
                    lambda requests: (
                        any(p['op'] == 'tasks.result' for p in requests)
                        and len([p for p in requests if p['op'] == 'artifacts.finish']) >= 3
                    )
                )
            )
            self.assertTrue(running[0])
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            with controller._lock:
                requests = list(controller.control_requests)

        stopping = [p['body'] for p in requests if p['op'] == 'tasks.progress' and p['body'].get('state') == 'stopping']
        results = [p['body'] for p in requests if p['op'] == 'tasks.result']
        self.assertEqual((len(stopping), len(results)), (1, 1))
        self.assertEqual(
            (stopping[0]['seq'], stopping[0]['stage'], stopping[0]['reason']),
            (4, 'stop', 'cancel'),
        )
        result = results[0]
        self.assertEqual(
            (result['seq'], result['state'], result['termination'], result['reason']),
            (5, 'canceled', 'confirmed', 'cancel'),
        )
        self.assertEqual([step['status'] for step in result['output']['steps']], ['passed', 'not_run'])
        self.assertEqual(
            sorted(p['body']['artifact_id'] for p in requests if p['op'] == 'artifacts.finish'),
            ['s1-1', 's1-2', 's1-t'],
        )
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_slow_continues_through_silent_and_stops_confirmed_on_reconcile(self) -> None:
        offered = [_two_steps('T1')]
        sessions = [0]
        running = [False]
        result_seq: list[int | None] = [None]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            op = payload['op']
            body = payload.get('body', {})
            if op == 'session.hello':
                sessions[0] += 1
            elif op == 'tasks.claim' and body.get('limit') and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
            elif op == 'tasks.progress' and body.get('state') == 'running':
                running[0] = True
            elif op == 'tasks.result':
                result_seq[0] = body['seq']
            elif op == 'tasks.reconcile' and sessions[0] >= 2 and running[0]:
                answer['body'] = {
                    'decisions': [
                        _decision(
                            held,
                            cancel_requested=True,
                            accepted_result_seq=result_seq[0] if held['state'] == 'canceled' else None,
                        )
                        for held in body.get('held', [])
                    ],
                    'missing': [],
                }
            return answer

        with (
            _FakeWebSocketServer(handler) as server,
            patch.object(constants, 'SLOW_SECONDS', 0.5),
            patch.object(constants, 'HEARTBEAT_INTERVAL_SECONDS', 0.02),
            patch.object(constants, 'SILENCE_SECONDS', 0.05),
            patch.object(constants, 'STOP_RESULT_SECONDS', 0.02),
            patch.object(constants, 'WS_RECONNECT_SECONDS', (0.01,)),
        ):
            self._write_profile(server.http_origin, scene='slow')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop, transport='wss')
            self.assertTrue(
                server.wait_for(
                    lambda requests: any(
                        p['op'] == 'tasks.progress' and p['body'].get('state') == 'running' for p in requests
                    )
                )
            )
            write_scene(self.paths, 'silent')
            self.assertTrue(
                server.wait_for(
                    lambda requests: (
                        len([p for p in requests if p['op'] == 'session.hello']) >= 2
                        and any(p['op'] == 'tasks.result' for p in requests)
                        and len([p for p in requests if p['op'] == 'artifacts.finish']) >= 3
                    )
                )
            )
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertTrue(server.wait_for(lambda _requests: len(server.close_codes) == 2))
            self.assertEqual(errors, [])
            with server._lock:
                requests = list(server.requests)
            close_codes = list(server.close_codes)

        hellos = [index for index, p in enumerate(requests) if p['op'] == 'session.hello']
        result_index = next(index for index, p in enumerate(requests) if p['op'] == 'tasks.result')
        stopping_index = next(
            index
            for index, p in enumerate(requests)
            if p['op'] == 'tasks.progress' and p['body'].get('state') == 'stopping'
        )
        self.assertEqual(len(hellos), 2)
        self.assertLess(hellos[1], stopping_index)
        self.assertLess(stopping_index, result_index)
        self.assertEqual(close_codes, [1006, 1000])
        result = requests[result_index]['body']
        self.assertEqual(
            (result['state'], result['termination'], result['reason'], result['seq']),
            ('canceled', 'confirmed', 'cancel', 5),
        )
        self.assertEqual([step['status'] for step in result['output']['steps']], ['passed', 'not_run'])

    def test_crash_opens_a_new_session_and_a_cleanup_ends_after_the_wait(self) -> None:
        assignment = _two_steps('T1')
        offered = [assignment]
        cleanup = [False]
        result_seq: list[int | None] = [None]

        def handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            op = payload['op']
            body = payload.get('body', {})
            if op == 'tasks.claim' and body.get('limit') and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
            elif op == 'tasks.result':
                result_seq[0] = body['seq']
            elif op == 'tasks.reconcile':
                updates = body.get('termination_updates', [])
                if updates:
                    answer['body'] = {
                        'decisions': [
                            _decision(
                                update,
                                cancel_requested=False,
                                accepted_result_seq=update['result_seq'],
                                resolved=True,
                                termination_update_accepted=True,
                            )
                            for update in updates
                        ],
                        'missing': [],
                    }
                else:
                    decisions = []
                    for held in body.get('held', []):
                        decision = _decision(held, cancel_requested=False, accepted_result_seq=result_seq[0])
                        if cleanup[0] and held['state'] == 'outcome_unknown':
                            decision['resolved'] = True
                        decisions.append(decision)
                    answer['body'] = {'decisions': decisions, 'missing': []}
            return answer

        with (
            _FakeWebSocketServer(handler) as server,
            patch.object(constants, 'SLOW_SECONDS', 5),
            patch.object(constants, 'CRASH_RESTART_SECONDS', 0.05),
            patch.object(constants, 'RECONCILE_INTERVAL_SECONDS', 0.02),
            patch.object(constants, 'RESOLVED_CONFIRM_SECONDS', 0.1),
            patch.object(constants, 'HEARTBEAT_INTERVAL_SECONDS', 0.04),
        ):
            self._write_profile(server.http_origin, scene='crash')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop, transport='wss')
            self.assertTrue(
                server.wait_for(
                    lambda requests: (
                        len([p for p in requests if p['op'] == 'session.hello']) >= 2
                        and any(p['op'] == 'tasks.result' for p in requests)
                        and any(
                            p['op'] == 'tasks.reconcile'
                            and any(held.get('state') == 'outcome_unknown' for held in p['body'].get('held', []))
                            for p in requests
                        )
                    )
                )
            )
            cleanup[0] = True
            self.assertTrue(
                server.wait_for(
                    lambda requests: any(
                        'termination_updates' in p['body'] for p in requests if p['op'] == 'tasks.reconcile'
                    )
                )
            )
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertTrue(server.wait_for(lambda _requests: len(server.close_codes) == 2))
            self.assertEqual(errors, [])
            with server._lock:
                requests = list(server.requests)
            close_codes = list(server.close_codes)

        self.assertEqual(close_codes, [1006, 1000])
        running = next(
            p['body'] for p in requests if p['op'] == 'tasks.progress' and p['body'].get('state') == 'running'
        )
        result_index = next(index for index, p in enumerate(requests) if p['op'] == 'tasks.result')
        result = requests[result_index]['body']
        self.assertEqual(
            (
                result['seq'],
                result['state'],
                result['stage'],
                result['producer'],
                result['termination'],
                result['reason'],
                result['started_at'],
                result['requested_model'],
                result['observed_model'],
                result['model_source'],
                result['applied_config_version'],
                result['output'],
            ),
            (
                4,
                'outcome_unknown',
                'report',
                'daemon',
                'unconfirmed',
                'restarted',
                running['started_at'],
                'mock-exec',
                None,
                'unconfirmed',
                'PF1:3',
                {},
            ),
        )
        # Searching again after index zero also checks that the first hello was the first request.
        self.assertGreater(
            next(index for index, p in enumerate(requests) if p['op'] == 'session.hello' and index > 0),
            next(index for index, p in enumerate(requests) if p['op'] == 'session.hello'),
        )
        self.assertLess(
            next(index for index, p in enumerate(requests) if p['op'] == 'session.hello' and index > 0),
            result_index,
        )
        held_after = next(
            p['body'] for p in requests[result_index + 1 :] if p['op'] == 'tasks.reconcile' and p['body'].get('held')
        )
        self.assertEqual(
            held_after['held'][0]['state'],
            'outcome_unknown',
        )
        update_index = next(
            index
            for index, p in enumerate(requests)
            if p['op'] == 'tasks.reconcile' and 'termination_updates' in p['body']
        )
        self.assertTrue(
            any(
                p['op'] == 'tasks.reconcile' and p['body']['held'] == [] and 'termination_updates' not in p['body']
                for p in requests[result_index + 1 : update_index]
            )
        )
        update_body = requests[update_index]['body']
        self.assertEqual((update_body['held_task_ids'], update_body['held']), ([], []))
        self.assertEqual(
            update_body['termination_updates'],
            [
                {
                    'task_id': 'T1',
                    'attempt_id': 'T1-A',
                    'dispatch_gen': 1,
                    'result_seq': 4,
                    'termination': 'confirmed',
                    'observed_at': update_body['termination_updates'][0]['observed_at'],
                }
            ],
        )
        self.assertRegex(
            update_body['termination_updates'][0]['observed_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$'
        )
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_a_restart_keeps_the_unsent_result_and_termination_confirmation(
        self,
    ) -> None:
        assignment = _two_steps('T1')
        offered = [assignment]
        running = [False]
        result_seq: list[int | None] = [None]

        def first_handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            answer = control_response(payload)
            op = payload['op']
            body = payload.get('body', {})
            if op == 'tasks.claim' and body.get('limit') and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
            elif op == 'tasks.progress' and body.get('state') == 'running':
                running[0] = True
            elif op == 'tasks.result':
                result_seq[0] = body['seq']
                return 500, {'error': {'code': 'internal', 'retryable': False}}
            elif op == 'tasks.reconcile' and running[0]:
                answer['body'] = {
                    'decisions': [
                        _decision(held, cancel_requested=True, accepted_result_seq=None)
                        for held in body.get('held', [])
                    ],
                    'missing': [],
                }
            return 200, answer

        with (
            FakeController() as controller,
            patch.object(constants, 'SLOW_SECONDS', 5),
            patch.object(constants, 'STOP_RESULT_SECONDS', 0.02),
            patch.object(constants, 'STOP_UNCONFIRMED_SECONDS', 0.08),
            patch.object(constants, 'HTTPS_POLL_SECONDS', 0.02),
            patch.object(constants, 'WS_RECONNECT_SECONDS', (0.01,)),
        ):
            controller.control_handler = first_handler
            self._write_profile(controller.origin, scene='stop-unconfirmed')
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop, transport='https')
            self.assertTrue(controller.wait_for(lambda requests: any(p['op'] == 'tasks.result' for p in requests)))
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            first_state = load_state(self.paths)
            first_task = first_state['assignments']['tasks']['T1']
            self.assertEqual(
                (first_task['state'], first_task['result']['state'], first_task['result']['termination']),
                ('canceled', 'canceled', 'unconfirmed'),
            )
            self.assertFalse(first_task.get('result_accepted'))
            self.assertIn('confirm_due_at', first_task)
            with controller._lock:
                first_result = next(p['body'] for p in controller.control_requests if p['op'] == 'tasks.result')
                controller.control_requests.clear()
            second_accepted: list[int | None] = [None]

            def second_handler(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
                answer = control_response(payload)
                op = payload['op']
                body = payload.get('body', {})
                if op == 'tasks.result':
                    second_accepted[0] = body['seq']
                    answer = control_response(payload)
                elif op == 'tasks.reconcile':
                    updates = body.get('termination_updates', [])
                    if updates:
                        answer['body'] = {
                            'decisions': [
                                _decision(
                                    update,
                                    cancel_requested=True,
                                    accepted_result_seq=update['result_seq'],
                                    termination_update_accepted=True,
                                )
                                for update in updates
                            ],
                            'missing': [],
                        }
                    else:
                        answer['body'] = {
                            'decisions': [
                                _decision(
                                    held,
                                    cancel_requested=True,
                                    accepted_result_seq=(second_accepted[0] if held['state'] == 'canceled' else None),
                                )
                                for held in body.get('held', [])
                            ],
                            'missing': [],
                        }
                return 200, answer

            controller.control_handler = second_handler
            second_stop = threading.Event()
            second_thread, second_errors = self._run_in_thread(second_stop, transport='https')
            self.assertTrue(
                controller.wait_for(
                    lambda requests: any(
                        p['op'] == 'tasks.reconcile' and 'termination_updates' in p['body'] for p in requests
                    )
                )
            )
            second_stop.set()
            second_thread.join(timeout=3.0)
            self.assertFalse(second_thread.is_alive())
            self.assertEqual(second_errors, [])
            with controller._lock:
                second_requests = list(controller.control_requests)

        resent = [p['body'] for p in second_requests if p['op'] == 'tasks.result']
        self.assertEqual(resent, [first_result])
        self.assertIn(
            'T1',
            next(p['body']['held_task_ids'] for p in second_requests if p['op'] == 'tasks.reconcile'),
        )
        updates = [
            p['body']['termination_updates'][0]
            for p in second_requests
            if p['op'] == 'tasks.reconcile' and 'termination_updates' in p['body']
        ]
        self.assertEqual(
            (updates[0]['task_id'], updates[0]['result_seq'], updates[0]['termination']),
            ('T1', 5, 'confirmed'),
        )
        self.assertEqual(load_state(self.paths)['assignments']['tasks'], {})

    def test_claim_body_has_only_claim_fields_while_reconcile_carries_termination_updates(self) -> None:
        requests: list[dict[str, Any]] = []

        def request(payload: dict[str, Any]) -> dict[str, Any]:
            requests.append(payload)
            return control_response(payload)

        assignments, tasks = self._direct_tasks(request)
        assignments.keep(_two_steps('T1'))
        assignments.update(
            'T1',
            state='canceled',
            seq=5,
            result={'seq': 5, 'state': 'canceled', 'termination': 'unconfirmed'},
            result_accepted=True,
            confirmed_at=task_module._now_text(),
        )
        tasks.reconcile_and_claim()

        reconciles = [p for p in requests if p['op'] == 'tasks.reconcile']
        claims = [p for p in requests if p['op'] == 'tasks.claim']
        self.assertTrue(reconciles)
        self.assertIn('termination_updates', reconciles[0]['body'])
        self.assertTrue(claims)
        self.assertEqual(set(claims[0]['body']), {'limit', 'held_task_ids', 'held'})

    def test_cancel_during_upload_and_after_end_is_already_terminal(self) -> None:
        incoming: list[dict[str, Any]] = []
        replies: list[dict[str, Any]] = []
        queued = [False]

        def request(payload: dict[str, Any]) -> dict[str, Any]:
            if payload['op'] == 'artifacts.chunk' and not queued[0]:
                queued[0] = True
                incoming.append(_cancel_frame('T1'))
            return control_response(payload)

        assignments, tasks = self._direct_tasks(request, incoming=incoming, replies=replies)
        assignments.keep(_two_steps('T1'))
        assignments.update('T1', state='running', seq=3, started_at=task_module._now_text())
        tasks._finish('T1')
        tasks.handle_incoming()
        self.assertEqual(
            replies,
            [
                {
                    'protocol_version': 1,
                    'op': 'tasks.cancel',
                    'request_id': 'cancel-1',
                    'device_id': 'D2',
                    'device_epoch': 8,
                    'session_id': 'S1',
                    'ok': True,
                    'body': {'received': True, 'status': 'already_terminal'},
                }
            ],
        )

        replies.clear()
        incoming.append(_cancel_frame('T1', request_id='cancel-2'))
        tasks.handle_incoming()
        self.assertEqual(replies[0]['body'], {'received': True, 'status': 'already_terminal'})

        replies.clear()
        incoming.append(_cancel_frame('UNSEEN', request_id='cancel-3', attempt_id='UNSEEN-A'))
        tasks.handle_incoming()
        self.assertEqual(replies[0]['ok'], False)
        self.assertEqual(replies[0]['error'], {'code': 'stale_dispatch', 'retryable': False})

    def test_a_never_started_task_resolved_true_is_dropped_without_slot_or_confirmation(self) -> None:
        requests: list[dict[str, Any]] = []
        offered = [_two_steps('N')]

        def request(payload: dict[str, Any]) -> dict[str, Any]:
            requests.append(payload)
            answer = control_response(payload)
            if payload['op'] == 'tasks.reconcile':
                answer['body'] = {
                    'decisions': [
                        {
                            'task_id': held['task_id'],
                            'attempt_id': held['attempt_id'],
                            'dispatch_gen': held['dispatch_gen'],
                            'start_request_id': None,
                            'start_decision': 'not_seen',
                            'cancel_requested': False,
                            'accepted_result_seq': None,
                            'resolved': True,
                        }
                        for held in payload['body']['held']
                    ],
                    'missing': [],
                }
            elif payload['op'] == 'tasks.claim' and payload['body']['limit'] and offered:
                answer['body'] = {'assignments': [offered.pop(0)], 'missing': []}
            return answer

        assignments, tasks = self._direct_tasks(request)
        assignments.keep(_two_steps('W'))
        tasks.reconcile_and_claim()

        self.assertNotIn('W', assignments.ids())
        new_task = assignments.task('N')
        self.assertEqual((new_task['state'], new_task.get('wait_reason')), ('running', None))
        self.assertTrue(all('termination_updates' not in p['body'] for p in requests))
        self.assertEqual(tasks.running(), ['claude_code'])

    def test_a_resolved_task_whose_exit_was_reported_takes_no_slot_again(self) -> None:
        requests: list[dict[str, Any]] = []

        def request(payload: dict[str, Any]) -> dict[str, Any]:
            requests.append(payload)
            if payload['op'] == 'artifacts.chunk':
                raise control_transport._TransientError('connection lost')
            answer = control_response(payload)
            if payload['op'] == 'tasks.reconcile':
                answer['body'] = {
                    'decisions': [
                        {
                            'task_id': held['task_id'],
                            'start_decision': 'granted',
                            'accepted_result_seq': held['seq'],
                            'resolved': True,
                        }
                        for held in payload['body']['held']
                    ],
                    'missing': [],
                }
            return answer

        assignments, tasks = self._direct_tasks(request)
        assignments.keep(_two_steps('T1'))
        assignments.update('T1', state='running', seq=3, started_at=task_module._now_text())
        with self.assertRaises(control_transport._TransientError):
            tasks._finish('T1')
        self.assertTrue(assignments.task('T1')['files'])

        tasks.reconcile_and_claim()
        self.assertEqual(tasks.running(), [])

        requests.clear()
        tasks.reconcile_and_claim()
        update = requests[0]['body']['termination_updates'][0]
        self.assertEqual((update['task_id'], update['result_seq'], update['termination']), ('T1', 4, 'confirmed'))

    def test_https_reconciles_at_the_https_poll_interval(self) -> None:
        with (
            FakeController() as controller,
            patch.object(constants, 'HTTPS_POLL_SECONDS', 0.05),
            patch.object(constants, 'RECONCILE_INTERVAL_SECONDS', 5),
        ):
            self._write_profile(controller.origin)
            stop = threading.Event()
            thread, errors = self._run_in_thread(stop, transport='https')
            deadline = time.monotonic() + 1.0
            reconciles: list[dict[str, Any]] = []
            while time.monotonic() < deadline:
                with controller._lock:
                    reconciles = [p for p in controller.control_requests if p['op'] == 'tasks.reconcile']
                if len(reconciles) >= 2:
                    break
                time.sleep(0.01)
            stop.set()
            thread.join(timeout=3.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertGreaterEqual(len(reconciles), 2)


if __name__ == '__main__':
    unittest.main()
