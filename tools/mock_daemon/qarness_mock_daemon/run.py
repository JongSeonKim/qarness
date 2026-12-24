"""Control run loop for the mock daemon over WSS or HTTPS."""

import base64
import json
import random
import threading
import time

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Never
from uuid import uuid4

import httpx

from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
from websockets.sync.client import ClientConnection
from websockets.sync.client import connect as ws_connect

from qarness_mock_daemon import constants
from qarness_mock_daemon.connect import format_contract_time, isolation_report
from qarness_mock_daemon.errors import MockDaemonError
from qarness_mock_daemon.execute import execute
from qarness_mock_daemon.origin import normalize_origin
from qarness_mock_daemon.state import (
    Assignments,
    ProfileLock,
    ProfilePaths,
    load_state,
    profile_paths,
    read_scene,
    spec_fingerprint,
    write_state,
)

Transport = Literal['wss', 'https']

# Codes that end the run because the registration or the daemon itself has to change.
_FINAL_REFUSALS = {
    'stale_epoch': 'stale_epoch: the controller no longer accepts this registration',
    'auth_expired': 'auth_expired: sign in again to reconnect',
    'incompatible_version': 'incompatible_version: update the daemon to continue',
}


@dataclass(frozen=True, slots=True)
class _Registration:
    origin: str
    access_token: str
    device_id: str
    device_epoch: int


class _TransientError(Exception):
    """A temporary transport or server condition that the run loop retries."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _SilenceError(Exception):
    """The scene asks to drop the connection and stay away for a while."""


class _PermanentError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _load_registration(paths: ProfilePaths, state: dict[str, Any]) -> _Registration:
    origin_value = state.get('server_origin')
    registration = state.get('registration')
    if not isinstance(origin_value, str) or not isinstance(registration, dict):
        raise MockDaemonError('the profile has no registration; run connect first')
    origin = normalize_origin(origin_value)
    access_token = registration.get('access_token')
    device_id = registration.get('device_id')
    device_epoch = registration.get('device_epoch')
    token_type = registration.get('token_type')
    if (
        not isinstance(access_token, str)
        or not access_token
        or not isinstance(device_id, str)
        or not device_id
        or not isinstance(device_epoch, int)
        or isinstance(device_epoch, bool)
        or device_epoch < 1
        or token_type != 'Bearer'
    ):
        raise MockDaemonError('the stored registration is not valid; run connect again')
    return _Registration(origin=origin, access_token=access_token, device_id=device_id, device_epoch=device_epoch)


def _provider_report(provider: str, scene: str, observed_at: str) -> dict[str, object]:
    login_expired = scene == 'login-expired' and provider == constants.LOGIN_EXPIRED_PROVIDER
    reasons: dict[str, str | None] = {'exec': None, 'review': None}
    if login_expired:
        reasons = dict.fromkeys(reasons, constants.LOGIN_EXPIRED_REASON)
    elif scene == 'review-unsupported':
        reasons['review'] = constants.REVIEW_UNSUPPORTED_REASON
    model_roles = () if scene == 'model-gone' else ('exec', 'review')
    if scene == 'review-unsupported':
        model_roles = ('exec',)
    return {
        'provider': provider,
        'installed': True,
        'version': 'mock',
        'login': 'expired' if login_expired else 'authenticated',
        'observed_at': observed_at,
        'reason': None,
        'models': [
            {
                'id': f'mock-{role}',
                'roles': [role],
                'efforts': ['low', 'medium', 'high'],
                'default_effort': 'medium',
            }
            for role in model_roles
        ],
        'roles': [{'role': role, 'ready': reason is None, 'reason': reason} for role, reason in reasons.items()],
    }


def _providers(scene: str, observed_at: str) -> list[dict[str, object]]:
    return [_provider_report(provider, scene, observed_at) for provider in ('claude_code', 'codex')]


def _hello_body(scene: str, observed_at: str) -> dict[str, object]:
    return {
        'daemon_version': constants.DAEMON_VERSION,
        'capabilities': list(constants.CLIENT_CAPABILITIES),
        'isolation': isolation_report(scene),
        'providers': _providers(scene, observed_at),
        'observed_at': observed_at,
    }


def _heartbeat_body(seq: int, scene: str, observed_at: str, running: list[str]) -> dict[str, object]:
    """One heartbeat; ``running`` names the provider of each task that holds a slot."""
    return {
        'heartbeat_seq': seq,
        'observed_at': observed_at,
        'isolation': isolation_report(scene),
        'isolation_observed_at': observed_at,
        'providers': _providers(scene, observed_at),
        'capacity': {
            'pc': {'used': len(running), 'limit': constants.SLOTS_PER_OS_USER},
            'providers': [
                {'provider': provider, 'used': running.count(provider), 'limit': constants.SLOTS_PER_PROVIDER}
                for provider in ('claude_code', 'codex')
            ],
        },
    }


def _now_text() -> str:
    return format_contract_time(datetime.now(UTC))


def _sample_time(scene: str) -> str:
    age = timedelta(seconds=constants.LATE_SAMPLE_SECONDS if scene == 'late' else 0)
    return format_contract_time(datetime.now(UTC) - age)


def _new_request_id(op: str) -> str:
    return f'{op}:{uuid4().hex}'


def _request_payload(
    *,
    op: str,
    body: dict[str, object],
    registration: _Registration,
    session_id: str | None,
    protocol_version: int,
    request_id: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        'protocol_version': protocol_version,
        'op': op,
        'request_id': request_id or _new_request_id(op),
        'device_id': registration.device_id,
        'device_epoch': registration.device_epoch,
        'body': body,
    }
    if session_id is not None:
        payload['session_id'] = session_id
    return payload


def _validate_response(data: object, payload: dict[str, object]) -> dict[str, object]:
    if not isinstance(data, dict):
        raise _PermanentError('invalid_response', 'the controller response is not a JSON object')
    if data.get('protocol_version') != constants.SUPPORTED_PROTOCOL_VERSION:
        raise _PermanentError('invalid_response', 'the controller response has an unsupported protocol version')
    for key in ('op', 'request_id', 'device_id', 'device_epoch'):
        if data.get(key) != payload.get(key):
            raise _PermanentError('invalid_response', f'the controller response does not match the request {key}')
    ok = data.get('ok')
    if not isinstance(ok, bool):
        raise _PermanentError('invalid_response', 'the controller response does not carry an ok flag')
    if ok:
        if not isinstance(data.get('body'), dict) or 'error' in data:
            raise _PermanentError('invalid_response', 'the controller response has an invalid body')
    elif not isinstance(data.get('error'), dict) or 'body' in data:
        raise _PermanentError('invalid_response', 'the controller response has an invalid error')
    return data


def _interpret(response: dict[str, object]) -> dict[str, object]:
    if response['ok']:
        body = response['body']
        assert isinstance(body, dict)
        return body
    error = response['error']
    assert isinstance(error, dict)
    code = error.get('code')
    retryable = error.get('retryable')
    if not isinstance(code, str) or not code or not isinstance(retryable, bool):
        raise _PermanentError('invalid_response', 'the controller error does not match the contract')
    if code == 'stale_session':
        raise _TransientError('stale_session')
    if code in _FINAL_REFUSALS:
        raise _PermanentError(code, _FINAL_REFUSALS[code])
    if retryable:
        raise _TransientError(code)
    raise _PermanentError(code, f'{code}: the controller refused the request')


def _perform(
    request: Callable[[dict[str, object]], dict[str, object]], payload: dict[str, object]
) -> dict[str, object]:
    response = _validate_response(request(payload), payload)
    return _interpret(response)


@dataclass(frozen=True, slots=True)
class _Tasks:
    """The task requests of one session, about the work the daemon holds."""

    request: Callable[[dict[str, object]], dict[str, object]]
    registration: _Registration
    session_id: str
    paths: ProfilePaths
    assignments: Assignments
    stop_event: threading.Event | None = None

    def reconcile_and_claim(self) -> None:
        answer = self._send('tasks.reconcile', self._keys())
        self._follow(answer)
        self.claim_and_start()

    def claim_and_start(self) -> None:
        """Take new work while a slot is free, and start what may be started."""
        while True:
            keys = self._keys()
            # Work waiting for a slot counts, so the daemon takes no more than it could run at once.
            limit = 1 if len(keys['held']) < constants.SLOTS_PER_OS_USER else 0
            result = self._send('tasks.claim', {'limit': limit} | keys)
            if limit and read_scene(self.paths) == 'claim-lost':
                # Throw the answer away and ask for what was assigned without asking for new work.
                result = self._send('tasks.claim', {'limit': 0} | keys)
            offered = result.get('assignments')
            if not isinstance(offered, list):
                raise _PermanentError('invalid_response', 'the controller claim response has no assignments')
            taken = False
            for assignment in offered:
                required = {'task_id', 'attempt_id', 'dispatch_gen', 'job_spec'}
                if not isinstance(assignment, dict) or not required <= set(assignment):
                    raise _PermanentError('invalid_response', 'the controller claim response has an invalid assignment')
                if assignment['task_id'] not in self.assignments.ids():
                    self.assignments.keep(assignment)
                    taken = True
            for task_id in self.assignments.ids():
                if self.assignments.task(task_id)['state'] == 'waiting':
                    self._start_when_free(task_id)
            if not taken:
                return

    def finish_due(self) -> None:
        """Report the end of each task that has run its time, then take the next work."""
        due = [task_id for task_id, left in self._time_left().items() if left <= 0]
        for task_id in due:
            self._finish(task_id)
        if due:
            self.claim_and_start()

    def seconds_until_due(self) -> float | None:
        return min(self._time_left().values(), default=None)

    def running(self) -> list[str]:
        """The provider of each task that holds a slot."""
        tasks = [self.assignments.task(task_id) for task_id in self.assignments.ids()]
        return [task['job_spec']['provider'] for task in tasks if task['state'] in ('start_pending', 'running')]

    def _time_left(self) -> dict[str, float]:
        now = datetime.now(UTC)
        left: dict[str, float] = {}
        for task_id in self.assignments.ids():
            task = self.assignments.task(task_id)
            if task['state'] == 'running':
                ends = datetime.fromisoformat(task['started_at']) + timedelta(seconds=constants.EXECUTE_SECONDS)
                left[task_id] = (ends - now).total_seconds()
        return left

    def _start_when_free(self, task_id: str) -> None:
        """Ask to start unless the PC or the provider is full, and say which while waiting."""
        task = self.assignments.task(task_id)
        running = self.running()
        full = None
        if len(running) >= constants.SLOTS_PER_OS_USER:
            full = 'pc_full'
        elif running.count(task['job_spec']['provider']) >= constants.SLOTS_PER_PROVIDER:
            full = 'provider_full'
        if full is None:
            self._ask_to_start(task_id)
        elif task.get('wait_reason') != full:
            self.assignments.update(task_id, seq=task['seq'] + 1, wait_reason=full)
            self._progress(task_id, stage='prepare', wait_reason=full)

    def _progress(self, task_id: str, *, stage: str, **said: object) -> None:
        task = self.assignments.task(task_id)
        body: dict[str, object] = {
            'task_id': task_id,
            'attempt_id': task['attempt_id'],
            'dispatch_gen': task['dispatch_gen'],
            'seq': task['seq'],
            'state': task['state'],
            'stage': stage,
            'producer': 'daemon',
            'observed_at': _now_text(),
        } | said
        try:
            self._send('tasks.progress', body)
        except _PermanentError as exc:
            if exc.code != 'stale_dispatch':
                raise
            self.assignments.drop(task_id)

    def _finish(self, task_id: str) -> None:
        """Store the one end report of a task that ran, then send it."""
        task = self.assignments.task(task_id)
        spec = task['job_spec']
        outcome = execute(spec, read_scene(self.paths))
        result = {
            'task_id': task_id,
            'attempt_id': task['attempt_id'],
            'dispatch_gen': task['dispatch_gen'],
            'seq': task['seq'] + 1,
            'state': outcome.state,
            'stage': 'execute',
            'producer': spec['provider'],
            'observed_at': _now_text(),
            'role': 'exec',
            'started_at': task['started_at'],
            'termination': 'confirmed',
            'reason': outcome.reason,
            'requested_model': spec['requested_model'],
            'observed_model': outcome.observed_model,
            'model_source': outcome.model_source,
            'applied_config_version': spec['config_version'],
            'output': outcome.output,
        }
        files = {item.artifact_id: base64.b64encode(item.data).decode('ascii') for item in outcome.files}
        changes: dict[str, object] = {'state': outcome.state, 'seq': result['seq'], 'result': result}
        if files:
            changes['files'] = files
            if read_scene(self.paths) == 'file-missing':
                ordered = self._ordered_artifacts(result, files)
                if ordered:
                    changes['missing_artifact'] = ordered[0]
        self.assignments.update(task_id, **changes)
        self._report(task_id)

    def _send(self, op: str, body: dict[str, object], *, request_id: str | None = None) -> dict[str, object]:
        payload = _request_payload(
            op=op,
            body=body,
            registration=self.registration,
            session_id=self.session_id,
            protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
            request_id=request_id,
        )
        return _perform(self.request, payload)

    def _keys(self) -> dict[str, object]:
        held = self.assignments.held()
        return {'held_task_ids': [task['task_id'] for task in held], 'held': held}

    def _follow(self, answer: dict[str, object]) -> None:
        """Act on what the controller recorded about each task the daemon holds."""
        decisions = answer.get('decisions')
        if not isinstance(decisions, list) or not all(
            isinstance(item, dict) and {'task_id', 'start_decision', 'accepted_result_seq'} <= set(item)
            for item in decisions
        ):
            raise _PermanentError('invalid_response', 'the controller reconcile response has invalid decisions')
        recorded = {item['task_id']: item for item in decisions}
        for task_id in self.assignments.ids():
            decision = recorded.get(task_id)
            task = self.assignments.task(task_id)
            if decision is None:
                self.assignments.drop(task_id)
            elif decision['accepted_result_seq'] is not None:
                if not task.get('files') or self._upload_files(task_id):
                    self.assignments.drop(task_id)
            elif 'result' in task:
                self._report(task_id)
            elif task['state'] == 'start_pending':
                if decision['start_decision'] == 'granted':
                    # The grant never arrived, so nothing was started.
                    self._end_unstarted(task_id, state='failed', reason='grant_lost')
                else:
                    # The same request is decided now if it was not seen, and gets the same reason if refused.
                    self._ask_to_start(task_id)

    def _ask_to_start(self, task_id: str) -> None:
        task = self.assignments.task(task_id)
        first = task['state'] == 'waiting'
        if first:
            self.assignments.update(
                task_id, state='start_pending', seq=task['seq'] + 1, start_request_id=_new_request_id('tasks.start')
            )
            task = self.assignments.task(task_id)
        body: dict[str, object] = {
            'task_id': task_id,
            'attempt_id': task['attempt_id'],
            'dispatch_gen': task['dispatch_gen'],
            'spec_fingerprint': spec_fingerprint(task['job_spec']),
        }
        try:
            answer = self._send('tasks.start', body, request_id=task['start_request_id'])
        except _PermanentError as exc:
            if exc.code != 'stale_dispatch':
                raise
            self.assignments.drop(task_id)
            return
        if first and read_scene(self.paths) == 'grant-lost':
            # Throw the answer away and lose the connection; the next session compares what it holds.
            raise _TransientError('grant lost')
        granted = answer.get('granted')
        reason = answer.get('reason')
        if granted is True:
            started_at = _now_text()
            self.assignments.update(task_id, state='running', seq=task['seq'] + 1, started_at=started_at)
            self._progress(
                task_id,
                stage='execute',
                started_at=started_at,
                applied_config_version=task['job_spec']['config_version'],
            )
        elif granted is False and isinstance(reason, str):
            ends = {'canceled': ('canceled', 'cancel'), 'already_granted': ('failed', 'grant_lost')}
            state, reported = ends.get(reason, ('rejected', reason))
            self._end_unstarted(task_id, state=state, reason=reported)
        else:
            raise _PermanentError('invalid_response', 'the controller start response has no decision')

    def _end_unstarted(self, task_id: str, *, state: str, reason: str) -> None:
        """Store the one end report of a task that started nothing, then send it."""
        task = self.assignments.task(task_id)
        result = {
            'task_id': task_id,
            'attempt_id': task['attempt_id'],
            'dispatch_gen': task['dispatch_gen'],
            'seq': task['seq'] + 1,
            'state': state,
            'stage': 'prepare',
            'producer': 'daemon',
            'observed_at': _now_text(),
            'role': 'exec',
            'started_at': None,
            'termination': 'not_started',
            'reason': reason,
            'requested_model': task['job_spec']['requested_model'],
            'observed_model': None,
            'model_source': 'unconfirmed',
            'applied_config_version': None,
            'output': {},
        }
        self.assignments.update(task_id, state=state, seq=result['seq'], result=result)
        self._report(task_id)

    def _report(self, task_id: str) -> None:
        """Send the stored end report until the controller has answered it."""
        result = self.assignments.task(task_id)['result']
        try:
            if read_scene(self.paths) == 'resend':
                # Throw the acceptance away and send the same report again.
                self._send('tasks.result', result)
            self._send('tasks.result', result)
        except _PermanentError as exc:
            if exc.code not in ('stale_dispatch', 'result_conflict'):
                raise
            self.assignments.drop(task_id)
            return
        if not self.assignments.task(task_id).get('files') or self._upload_files(task_id):
            self.assignments.drop(task_id)

    def _ordered_artifacts(self, result: dict[str, object], files: dict[str, str]) -> list[str]:
        output = result.get('output')
        steps = output.get('steps') if isinstance(output, dict) else None
        ordered: list[str] = []
        if isinstance(steps, list):
            for step in steps:
                ids = step.get('artifact_ids') if isinstance(step, dict) else None
                if not isinstance(ids, list):
                    continue
                for artifact_id in ids:
                    if isinstance(artifact_id, str) and artifact_id in files and artifact_id not in ordered:
                        ordered.append(artifact_id)
        for artifact_id in files:
            if artifact_id not in ordered:
                ordered.append(artifact_id)
        return ordered

    def _upload_files(self, task_id: str) -> bool:
        """Upload the stored files in result order, keeping what is left in the profile state."""
        task = self.assignments.task(task_id)
        files = task.get('files')
        if not isinstance(files, dict):
            return True
        remaining = {str(key): str(value) for key, value in files.items()}
        missing = task.get('missing_artifact')
        for artifact_id in self._ordered_artifacts(task['result'], remaining):
            if artifact_id not in remaining:
                continue
            if artifact_id == missing:
                if not self._fail_artifact(task_id, artifact_id):
                    return False
            else:
                data = base64.b64decode(remaining[artifact_id])
                if not self._upload_artifact(task_id, artifact_id, data, task):
                    return False
            remaining.pop(artifact_id, None)
            self.assignments.set_files(task_id, remaining)
        return True

    def _fail_artifact(self, task_id: str, artifact_id: str) -> bool:
        task = self.assignments.task(task_id)
        body = {
            'task_id': task_id,
            'attempt_id': task['attempt_id'],
            'dispatch_gen': task['dispatch_gen'],
            'artifact_id': artifact_id,
            'reason': 'file_missing',
        }
        try:
            self._send('artifacts.fail', body)
        except _PermanentError as exc:
            if exc.code != 'stale_dispatch':
                raise
        return True

    def _artifact_state(self, task_id: str, artifact_id: str) -> str | None:
        task = self.assignments.task(task_id)
        body = {
            'task_id': task_id,
            'attempt_id': task['attempt_id'],
            'dispatch_gen': task['dispatch_gen'],
            'artifact_id': artifact_id,
        }
        try:
            answer = self._send('artifacts.status', body)
        except _PermanentError:
            return None
        state = answer.get('state')
        return state if isinstance(state, str) else None

    def _wait_finish_retry(self, attempt: int) -> bool:
        delays = constants.FINISH_RETRY_SECONDS
        delay = delays[min(attempt, len(delays) - 1)]
        if self.stop_event is not None:
            return not self.stop_event.wait(float(delay))
        time.sleep(float(delay))
        return True

    def _upload_artifact(  # ruff:ignore[complex-structure]
        self, task_id: str, artifact_id: str, data: bytes, task: dict[str, Any]
    ) -> bool:
        """Upload one file in chunks, cutting once at the second chunk in the upload-cut scene."""
        base = {
            'task_id': task_id,
            'attempt_id': task['attempt_id'],
            'dispatch_gen': task['dispatch_gen'],
            'artifact_id': artifact_id,
        }
        chunks = [
            data[index : index + constants.UPLOAD_CHUNK_BYTES]
            for index in range(0, len(data), constants.UPLOAD_CHUNK_BYTES)
        ]
        for _round in range(3):
            upload_id = f'U{uuid4().hex[:16]}'
            begin_body = base | {'upload_id': upload_id, 'size_bytes': len(data)}
            try:
                answer = self._send('artifacts.begin', begin_body)
            except _PermanentError as exc:
                if exc.code in ('stale_dispatch', 'artifact_not_declared'):
                    return True
                if exc.code != 'conflict':
                    raise
                if self._artifact_state(task_id, artifact_id) in ('complete', 'failed'):
                    return True
                continue
            if answer.get('state') in ('complete', 'failed'):
                return True
            if answer.get('state') != 'uploading':
                raise _PermanentError('invalid_response', 'the controller begin response has no upload state')
            try:
                for index, chunk in enumerate(chunks):
                    if (
                        index == 1
                        and read_scene(self.paths) == 'upload-cut'
                        and not self.assignments.task(task_id).get('cut_done')
                    ):
                        self.assignments.update(task_id, cut_done=True)
                        raise _TransientError('upload cut')
                    chunk_body = base | {
                        'upload_id': upload_id,
                        'index': index,
                        'data_base64': base64.b64encode(chunk).decode('ascii'),
                    }
                    self._send('artifacts.chunk', chunk_body)
            except _PermanentError as exc:
                if exc.code == 'stale_dispatch':
                    return True
                if exc.code == 'conflict':
                    continue
                raise
            finish_body = base | {'upload_id': upload_id}
            finish_request = _new_request_id('artifacts.finish')
            retry = 0
            while True:
                try:
                    finished = self._send('artifacts.finish', finish_body, request_id=finish_request)
                except _TransientError as exc:
                    if exc.code != 'unavailable':
                        raise
                    if not self._wait_finish_retry(retry):
                        return False
                    retry += 1
                    continue
                except _PermanentError as exc:
                    if exc.code == 'stale_dispatch':
                        return True
                    if exc.code == 'conflict':
                        if self._artifact_state(task_id, artifact_id) in ('complete', 'failed'):
                            return True
                        break
                    raise
                state = finished.get('state')
                if state in ('complete', 'failed'):
                    return True
                raise _PermanentError('invalid_response', 'the controller finish response has no settled state')
        raise _PermanentError('conflict', 'conflict: the upload round could not be kept')


def _negotiate(
    request: Callable[[dict[str, object]], dict[str, object]], registration: _Registration, paths: ProfilePaths
) -> str:
    scene = read_scene(paths)
    protocol_version = (
        constants.OLD_PROTOCOL_VERSION if scene == 'old-protocol' else constants.SUPPORTED_PROTOCOL_VERSION
    )
    observed_at = _now_text()
    hello_payload = _request_payload(
        op='session.hello',
        body=_hello_body(scene, observed_at),
        registration=registration,
        session_id=None,
        protocol_version=protocol_version,
    )
    hello_body = _perform(request, hello_payload)
    compatible = hello_body.get('compatible')
    if not isinstance(compatible, bool):
        raise _PermanentError('invalid_response', 'the controller hello response has no compatible flag')
    if not compatible:
        reason = hello_body.get('reason')
        if not isinstance(reason, str) or not reason:
            reason = 'capability_missing'
        raise _PermanentError(reason, f'update_required: {reason}')
    session_id = hello_body.get('session_id')
    if not isinstance(session_id, str) or not session_id:
        raise _PermanentError('invalid_response', 'the controller hello response has no session_id')
    return session_id


def _backoff_delay(attempt: int) -> float:
    delays = constants.WS_RECONNECT_SECONDS
    delay = delays[min(attempt, len(delays) - 1)]
    return float(delay) * random.uniform(0.8, 1.0)


def _wait(seconds: float, stop_event: threading.Event | None) -> None:
    if seconds <= 0:
        return
    if stop_event is not None:
        stop_event.wait(seconds)
    else:
        time.sleep(seconds)


def _stopping(stop_event: threading.Event | None) -> bool:
    return stop_event is not None and stop_event.is_set()


def _error_object(error: object) -> tuple[str, bool] | None:
    if not isinstance(error, dict):
        return None
    code = error.get('code')
    if not isinstance(code, str):
        return None
    retryable = error.get('retryable')
    return code, retryable if isinstance(retryable, bool) else False


def _plain_error_from_http(response: httpx.Response) -> tuple[str, bool] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get('error')
    if isinstance(error, str) and error:
        return error, False
    return _error_object(error)


def _handle_http_error(status: int, code: str | None, *, retryable: bool | None) -> Never:
    if status >= 500:
        raise _TransientError(code or 'unavailable')
    if code in _FINAL_REFUSALS:
        raise _PermanentError(code, _FINAL_REFUSALS[code])
    if status == 401:
        raise _PermanentError('auth_expired', _FINAL_REFUSALS['auth_expired'])
    if retryable:
        raise _TransientError(code or 'unavailable')
    raise _PermanentError(code or 'invalid_request', f'{code or "invalid_request"}: the controller refused the request')


def _http_request(
    client: httpx.Client,
    registration: _Registration,
    payload: dict[str, object],
) -> dict[str, object]:
    try:
        response = client.post(
            f'{registration.origin}/v1/control',
            headers={'Authorization': f'Bearer {registration.access_token}'},
            json=payload,
        )
    except httpx.HTTPError as exc:
        raise _TransientError('transport failed') from exc
    if response.status_code != 200:
        parsed = _plain_error_from_http(response)
        code, retryable = parsed if parsed is not None else (None, False)
        _handle_http_error(response.status_code, code, retryable=retryable)
    try:
        data = response.json()
    except ValueError as exc:
        raise _PermanentError('invalid_response', 'the controller response is not valid JSON') from exc
    return _validate_response(data, payload)


def _run_session(
    request: Callable[[dict[str, object]], dict[str, object]],
    registration: _Registration,
    paths: ProfilePaths,
    assignments: Assignments,
    stop_event: threading.Event | None,
    on_acknowledged: Callable[[], None],
    falls_silent: Callable[[str], bool],
    pause: Callable[[float], None],
) -> None:
    session_id = _negotiate(request, registration, paths)
    heartbeat_seq = 0
    tasks = _Tasks(request, registration, session_id, paths, assignments, stop_event)

    def heartbeat() -> None:
        nonlocal heartbeat_seq
        scene = read_scene(paths)
        if falls_silent(scene):
            raise _SilenceError
        heartbeat_seq += 1
        payload = _request_payload(
            op='session.heartbeat',
            body=_heartbeat_body(heartbeat_seq, scene, _sample_time(scene), tasks.running()),
            registration=registration,
            session_id=session_id,
            protocol_version=constants.SUPPORTED_PROTOCOL_VERSION,
        )
        _perform(request, payload)

    # The first heartbeat comes before the first claim: the controller judges readiness from heartbeats only. The
    # connection counts as working once all of them are answered.
    heartbeat()
    next_heartbeat = time.monotonic() + constants.HEARTBEAT_INTERVAL_SECONDS
    tasks.reconcile_and_claim()
    next_reconcile = time.monotonic() + constants.RECONCILE_INTERVAL_SECONDS
    on_acknowledged()
    while not _stopping(stop_event):
        if time.monotonic() >= next_heartbeat:
            heartbeat()
            on_acknowledged()
            next_heartbeat = time.monotonic() + constants.HEARTBEAT_INTERVAL_SECONDS
        if time.monotonic() >= next_reconcile:
            tasks.reconcile_and_claim()
            next_reconcile = time.monotonic() + constants.RECONCILE_INTERVAL_SECONDS
        tasks.finish_due()
        remaining = min(next_heartbeat, next_reconcile) - time.monotonic()
        due = tasks.seconds_until_due()
        if due is not None:
            remaining = min(remaining, due)
        if remaining > 0:
            pause(remaining)


def _run_https_session(
    client: httpx.Client,
    registration: _Registration,
    paths: ProfilePaths,
    assignments: Assignments,
    stop_event: threading.Event | None,
    on_acknowledged: Callable[[], None],
    falls_silent: Callable[[str], bool],
) -> None:
    def request(payload: dict[str, object]) -> dict[str, object]:
        return _http_request(client, registration, payload)

    def pause(remaining: float) -> None:
        _wait(min(remaining, constants.HTTPS_POLL_SECONDS if stop_event is None else 0.2), stop_event)

    _run_session(request, registration, paths, assignments, stop_event, on_acknowledged, falls_silent, pause)


def _connection_error(exc: ConnectionClosed | OSError) -> Exception:
    if isinstance(exc, ConnectionClosed) and exc.rcvd is not None and exc.rcvd.code in (1008, 1009):
        return _PermanentError('invalid_request', 'invalid_request: the controller closed the connection')
    return _TransientError('connection lost')


def _ws_url(origin: str) -> str:
    if origin.startswith('https://'):
        return 'wss://' + origin.removeprefix('https://')
    return 'ws://' + origin.removeprefix('http://')


def _ws_request(connection: ClientConnection, payload: dict[str, object]) -> dict[str, object]:
    try:
        connection.send(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
        deadline = time.monotonic() + constants.RESPONSE_TIMEOUT_SECONDS
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _TransientError('response timeout')
            raw = connection.recv(timeout=remaining)
            if isinstance(raw, bytes):
                continue
            try:
                data = json.loads(raw)
            except ValueError as exc:
                raise _PermanentError('invalid_response', 'the controller response is not valid JSON') from exc
            if not isinstance(data, dict) or data.get('request_id') != payload.get('request_id'):
                continue
            return _validate_response(data, payload)
    except TimeoutError as exc:
        raise _TransientError('response timeout') from exc
    except (ConnectionClosed, OSError) as exc:
        raise _connection_error(exc) from exc


def _ws_wait(connection: ClientConnection, timeout: float) -> None:
    try:
        connection.recv(timeout=timeout)
    except TimeoutError:
        return
    except (ConnectionClosed, OSError) as exc:
        raise _connection_error(exc) from exc


@contextmanager
def _open_websocket(registration: _Registration) -> Any:
    try:
        connection = ws_connect(
            f'{_ws_url(registration.origin)}/v1/control',
            additional_headers={'Authorization': f'Bearer {registration.access_token}'},
            open_timeout=constants.RESPONSE_TIMEOUT_SECONDS,
            close_timeout=constants.RESPONSE_TIMEOUT_SECONDS,
            proxy=None,
        )
    except InvalidStatus as exc:
        parsed = _plain_error_from_http_response_bytes(bytes(exc.response.body))
        code, retryable = parsed if parsed is not None else (None, False)
        _handle_http_error(exc.response.status_code, code, retryable=retryable)
    except (OSError, TimeoutError, WebSocketException) as exc:
        raise _TransientError('connection failed') from exc
    with connection:
        yield connection


def _plain_error_from_http_response_bytes(body: bytes) -> tuple[str, bool] | None:
    try:
        payload = json.loads(body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return None
    return _error_object(payload.get('error')) if isinstance(payload, dict) else None


def _run_wss_session(
    connection: ClientConnection,
    registration: _Registration,
    paths: ProfilePaths,
    assignments: Assignments,
    stop_event: threading.Event | None,
    on_acknowledged: Callable[[], None],
    falls_silent: Callable[[str], bool],
) -> None:
    def request(payload: dict[str, object]) -> dict[str, object]:
        return _ws_request(connection, payload)

    def pause(remaining: float) -> None:
        _ws_wait(connection, min(remaining, 0.2) if stop_event is not None else remaining)

    _run_session(request, registration, paths, assignments, stop_event, on_acknowledged, falls_silent, pause)


def _run_transport(
    registration: _Registration,
    paths: ProfilePaths,
    assignments: Assignments,
    transport: Transport,
    stop_event: threading.Event | None,
) -> None:
    attempt = 0
    silenced = False

    def acknowledged() -> None:
        nonlocal attempt
        attempt = 0

    def falls_silent(scene: str) -> bool:
        # Once per selection of the scene: the daemon comes back and reports while it is still selected.
        nonlocal silenced
        falls = scene == 'silent' and not silenced
        silenced = scene == 'silent'
        return falls

    client = httpx.Client(
        timeout=httpx.Timeout(constants.RESPONSE_TIMEOUT_SECONDS),
        follow_redirects=False,
        trust_env=False,
    )
    try:
        while not _stopping(stop_event):
            try:
                if transport == 'wss':
                    with _open_websocket(registration) as connection:
                        try:
                            _run_wss_session(
                                connection, registration, paths, assignments, stop_event, acknowledged, falls_silent
                            )
                        except _SilenceError:
                            # Vanish without a close frame, as a PC that lost its network does.
                            connection.close_socket()
                            raise
                else:
                    _run_https_session(client, registration, paths, assignments, stop_event, acknowledged, falls_silent)
            except _SilenceError:
                _wait(constants.SILENCE_SECONDS, stop_event)
            except _TransientError:
                _wait(_backoff_delay(attempt), stop_event)
                attempt += 1
            else:
                return
    finally:
        client.close()


def clear_registration(paths: ProfilePaths, state: dict[str, Any]) -> None:
    state.pop('registration', None)
    write_state(paths, state)


def run(
    *,
    profile: str = 'default',
    transport: Transport = 'wss',
    home: Path | None = None,
    stop_event: threading.Event | None = None,
) -> None:
    """Negotiate and keep sending control requests until stopped or refused."""
    paths = profile_paths(profile, home=home)
    with ProfileLock(paths):
        state = load_state(paths)
        registration = _load_registration(paths, state)
        stored = state['registration']
        owner = [stored.get('controller_id'), stored.get('account_ref'), registration.device_epoch]
        try:
            _run_transport(registration, paths, Assignments(paths, state, owner), transport, stop_event)
        except _PermanentError as exc:
            if exc.code == 'stale_epoch':
                clear_registration(paths, state)
            raise MockDaemonError(exc.message) from None
