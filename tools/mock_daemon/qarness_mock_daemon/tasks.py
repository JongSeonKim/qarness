import base64
import threading
import time

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from qarness_mock_daemon import constants
from qarness_mock_daemon.connect import format_contract_time
from qarness_mock_daemon.control_transport import (
    _FINAL_REFUSALS,
    _PermanentError,
    _Registration,
    _RestartError,
    _TransientError,
    _new_request_id,
    _perform,
    _request_payload,
)
from qarness_mock_daemon.execute import Outcome, execute, restarted, stopped
from qarness_mock_daemon.state import (
    Assignments,
    ProfilePaths,
    read_scene,
    spec_fingerprint,
)

_TERMINAL_STATES = frozenset({
    'rejected',
    'canceled',
    'expired',
    'failed',
    'timed_out',
    'succeeded',
    'start_unknown',
    'outcome_unknown',
})


def _now_text() -> str:
    return format_contract_time(datetime.now(UTC))


def _time_after(seconds: float) -> str:
    return format_contract_time(datetime.now(UTC) + timedelta(seconds=seconds))


def _due_at(value: object, now: datetime) -> bool:
    if not isinstance(value, str):
        return False
    return datetime.fromisoformat(value) <= now


def _seconds_until(value: object, now: datetime) -> float | None:
    if not isinstance(value, str):
        return None
    return (datetime.fromisoformat(value) - now).total_seconds()


def _named(task_id: str, task: dict[str, Any]) -> dict[str, object]:
    return {'task_id': task_id, 'attempt_id': task['attempt_id'], 'dispatch_gen': task['dispatch_gen']}


def _ended(task: dict[str, Any]) -> bool:
    return 'result' in task or task['state'] in _TERMINAL_STATES


def _ends_at(task: dict[str, Any]) -> datetime:
    duration = float(task.get('execute_seconds', constants.EXECUTE_SECONDS))
    return datetime.fromisoformat(task['started_at']) + timedelta(seconds=duration)


def _end_report(
    task_id: str, task: dict[str, Any], outcome: Outcome, *, stage: str, producer: str, termination: str
) -> dict[str, object]:
    spec = task['job_spec']
    started = termination != 'not_started'
    report = _named(task_id, task) | {
        'seq': task['seq'] + 1,
        'state': outcome.state,
        'stage': stage,
        'producer': producer,
        'observed_at': _now_text(),
        'role': spec.get('role', 'exec'),
        'started_at': task['started_at'] if started else None,
        'termination': termination,
        'reason': outcome.reason,
        'requested_model': spec['requested_model'],
        'observed_model': outcome.observed_model,
        'model_source': outcome.model_source,
        'applied_config_version': spec['config_version'] if started else None,
        'output': outcome.output,
    }
    if outcome.evidence_access is not None:
        report['evidence_access'] = list(outcome.evidence_access)
    return report


@dataclass(frozen=True, slots=True)
class _Tasks:
    request: Callable[[dict[str, object]], dict[str, object]]
    registration: _Registration
    session_id: str
    paths: ProfilePaths
    assignments: Assignments
    stop_event: threading.Event | None
    incoming: list[dict[str, object]]
    respond: Callable[[dict[str, object]], None] | None

    def reconcile_and_claim(self) -> None:
        self.handle_incoming()
        answer = self._send('tasks.reconcile', self._keys())
        self.handle_incoming()
        self._follow(answer)
        self.claim_and_start()

    def handle_incoming(self) -> None:
        while frame := next((item for item in self.incoming if item.get('op') == 'tasks.cancel'), None):
            self.incoming.remove(frame)
            self._handle_cancel_request(frame)

    def claim_if_woken(self) -> None:
        if self._answer_wakes():
            self.claim_and_start()

    def _answer_wakes(self) -> bool:
        # One claim covers all pending wakes, but each notice needs its own acknowledgement.
        woken = [frame for frame in self.incoming if frame.get('op') == 'tasks.wake']
        self.incoming[:] = [frame for frame in self.incoming if frame.get('op') != 'tasks.wake']
        for frame in woken:
            self._reply(frame, body={'received': True})
        return bool(woken)

    def report_restart_pending(self) -> None:
        for task_id in list(self.assignments.ids()):
            task = self.assignments.task(task_id)
            if task.get('resolved') or not task.get('crash_pending'):
                continue
            if task['state'] != 'running':
                self.assignments.update(task_id, crash_pending=False)
                continue
            self._end(
                task_id,
                restarted(task['job_spec']),
                stage='report',
                producer='daemon',
                termination='unconfirmed',
                crash_pending=False,
            )

    def claim_and_start(self) -> None:
        while True:
            self._answer_wakes()
            keys = self._claim_keys()
            # Work waiting for a slot counts, so the daemon takes no more than it could run at once.
            limit = 1 if len(keys['held']) < constants.SLOTS_PER_OS_USER else 0
            result = self._send('tasks.claim', {'limit': limit} | keys)
            if limit and read_scene(self.paths) == 'claim-lost':
                # A zero limit recovers the lost assignment without taking new work.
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
                task = self.assignments.task(task_id)
                if not task.get('resolved') and task['state'] == 'waiting':
                    self._start_when_free(task_id)
            if not taken:
                return

    def finish_due(self) -> None:
        now = datetime.now(UTC)
        scene = read_scene(self.paths)
        crashing = self._crashing_tasks(now, scene)
        if crashing:
            for task_id in crashing:
                self.assignments.update(task_id, crash_pending=True)
            raise _RestartError
        due_finished = False
        confirmed_ready = False
        for task_id in list(self.assignments.ids()):
            finished, confirmed = self._finish_one_due(task_id, now)
            due_finished = due_finished or finished
            confirmed_ready = confirmed_ready or confirmed
        if confirmed_ready:
            self.reconcile_and_claim()
        elif due_finished:
            self.claim_and_start()

    def _crashing_tasks(self, now: datetime, scene: str) -> list[str]:
        if scene != 'crash':
            return []
        crashing: list[str] = []
        for task_id in self.assignments.ids():
            task = self.assignments.task(task_id)
            if task.get('resolved') or task['state'] != 'running':
                continue
            started = datetime.fromisoformat(task['started_at'])
            if started + timedelta(seconds=constants.CRASH_RESTART_SECONDS) <= now:
                crashing.append(task_id)
        return crashing

    def _finish_one_due(self, task_id: str, now: datetime) -> tuple[bool, bool]:
        if task_id not in self.assignments.ids():
            return False, False
        task = self.assignments.task(task_id)
        finished = False
        if not task.get('resolved'):
            state = task['state']
            if state == 'running' and _ends_at(task) <= now:
                self._finish(task_id)
                finished = True
            elif state == 'stopping' and _due_at(task.get('stop_due_at'), now):
                self._finish_stop(task_id)
                finished = True
            if task_id not in self.assignments.ids():
                return finished, False
        return finished, self._confirm_if_due(task_id, now)

    def _confirm_if_due(self, task_id: str, now: datetime) -> bool:
        task = self.assignments.task(task_id)
        if task.get('confirmed_at') or not _due_at(task.get('confirm_due_at'), now):
            return False
        self.assignments.update(task_id, confirmed_at=_now_text())
        return True

    def seconds_until_due(self) -> float | None:
        now = datetime.now(UTC)
        scene = read_scene(self.paths)
        deadlines: list[float] = []
        for task_id in self.assignments.ids():
            deadlines.extend(self._task_deadlines(self.assignments.task(task_id), now, scene))
        return min(deadlines) if deadlines else None

    @staticmethod
    def _task_deadlines(task: dict[str, Any], now: datetime, scene: str) -> list[float]:
        deadlines: list[float] = []
        if not task.get('resolved'):
            if task['state'] == 'running':
                deadlines.append((_ends_at(task) - now).total_seconds())
                if scene == 'crash':
                    started = datetime.fromisoformat(task['started_at'])
                    crashes_at = started + timedelta(seconds=constants.CRASH_RESTART_SECONDS)
                    deadlines.append((crashes_at - now).total_seconds())
            elif task['state'] == 'stopping':
                left = _seconds_until(task.get('stop_due_at'), now)
                if left is not None:
                    deadlines.append(left)
        if not task.get('confirmed_at'):
            left = _seconds_until(task.get('confirm_due_at'), now)
            if left is not None:
                deadlines.append(left)
        return deadlines

    def running(self) -> list[str]:
        tasks = [self.assignments.task(task_id) for task_id in self.assignments.ids()]
        return [task['job_spec']['provider'] for task in tasks if self._holds_slot(task)]

    @staticmethod
    def _holds_slot(task: dict[str, Any]) -> bool:
        if task.get('resolved'):
            return not task.get('confirmed_at')
        state = task['state']
        if state in ('start_pending', 'running', 'stopping'):
            return True
        if state == 'waiting':
            return False
        result = task.get('result')
        if not isinstance(result, dict) or result.get('termination') != 'unconfirmed':
            return False
        return not task.get('confirmed_at')

    def _start_when_free(self, task_id: str) -> None:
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

    def _progress(self, task_id: str, *, stage: str, **said: object) -> bool:
        task = self.assignments.task(task_id)
        body: dict[str, object] = (
            _named(task_id, task)
            | {
                'seq': task['seq'],
                'state': task['state'],
                'stage': stage,
                'producer': 'daemon',
                'observed_at': _now_text(),
            }
            | said
        )
        try:
            self._send('tasks.progress', body)
        except _PermanentError as exc:
            if exc.code != 'stale_dispatch':
                raise
            self.assignments.drop(task_id)
            return False
        return True

    def _finish(self, task_id: str) -> None:
        task = self.assignments.task(task_id)
        outcome = execute(task['job_spec'], read_scene(self.paths))
        if outcome.evidence_access is not None:
            whole = self._read_evidence(task_id)
            if whole is None:
                return
            if not whole:
                outcome = Outcome('failed', constants.EVIDENCE_UNAVAILABLE_REASON, None, {})
        kept: dict[str, object] = {}
        if outcome.files and read_scene(self.paths) == 'file-missing':
            kept['missing_artifact'] = outcome.files[0].artifact_id
        self._end(
            task_id,
            outcome,
            stage='execute',
            producer=task['job_spec']['provider'],
            termination='confirmed',
            **kept,
        )

    def _read_evidence(self, task_id: str) -> bool | None:
        # None means there is nothing to report now: the assignment is gone or the daemon is stopping.
        spec = self.assignments.task(task_id)['job_spec']
        for evidence_ref in spec['evidence_refs']:
            whole = self._read_artifact(task_id, spec['source_attempt'], evidence_ref)
            if not whole:
                return whole
        return True

    def _read_artifact(self, task_id: str, source: dict[str, object], evidence_ref: str) -> bool | None:
        base = _named(task_id, self.assignments.task(task_id)) | {
            'source_attempt': source,
            'evidence_ref': evidence_ref,
        }
        received = 0
        index = 0
        while True:
            body = base | {'index': index}
            request_id = _new_request_id('artifacts.read')
            retry = 0
            while True:
                try:
                    piece = self._send('artifacts.read', body, request_id=request_id)
                    break
                except _TransientError as exc:
                    if exc.code != 'unavailable':
                        raise
                    if not self._wait_retry(retry):
                        return None
                    retry += 1
                except _PermanentError as exc:
                    if exc.code == 'stale_dispatch':
                        self.assignments.drop(task_id)
                        return None
                    if exc.code == 'invalid_response' or exc.code in _FINAL_REFUSALS:
                        raise
                    return False
            received += len(base64.b64decode(piece['data_base64']))
            if piece['last']:
                return received == piece['size_bytes']
            index += 1

    def _finish_stop(self, task_id: str) -> None:
        task = self.assignments.task(task_id)
        confirmed = not task.get('stop_unconfirmed')
        kept: dict[str, object] = {}
        if not confirmed:
            kept['confirm_due_at'] = _time_after(constants.STOP_UNCONFIRMED_SECONDS)
        self._end(
            task_id,
            stopped(task['job_spec'], confirmed=confirmed),
            stage='stop',
            producer='daemon',
            termination='confirmed' if confirmed else 'unconfirmed',
            **kept,
        )

    def _end(
        self, task_id: str, outcome: Outcome, *, stage: str, producer: str, termination: str, **kept: object
    ) -> None:
        # Persist the result before sending so a restart can replay the same report.
        task = self.assignments.task(task_id)
        result = _end_report(task_id, task, outcome, stage=stage, producer=producer, termination=termination)
        if outcome.files:
            kept['files'] = {item.artifact_id: base64.b64encode(item.data).decode('ascii') for item in outcome.files}
        self.assignments.update(
            task_id, state=outcome.state, seq=result['seq'], result=result, result_accepted=False, **kept
        )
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

    def _termination_updates(self) -> list[dict[str, object]]:
        updates: list[dict[str, object]] = []
        for task_id in self.assignments.ids():
            task = self.assignments.task(task_id)
            if not task.get('confirmed_at'):
                continue
            if not task.get('resolved') and not task.get('result_accepted'):
                continue
            result = task.get('result')
            result_seq = result.get('seq') if isinstance(result, dict) else None
            if not isinstance(result_seq, int):
                result_seq = task['seq']
            updates.append(
                _named(task_id, task)
                | {
                    'result_seq': result_seq,
                    'termination': 'confirmed',
                    'observed_at': task['confirmed_at'],
                }
            )
        return updates

    def _keys(self) -> dict[str, object]:
        body = self._claim_keys()
        updates = self._termination_updates()
        if updates:
            body['termination_updates'] = updates
        return body

    def _claim_keys(self) -> dict[str, object]:
        held = self.assignments.held()
        return {'held_task_ids': [task['task_id'] for task in held], 'held': held}

    def _follow(self, answer: dict[str, object]) -> None:
        decisions = answer.get('decisions')
        if not isinstance(decisions, list) or not all(
            isinstance(item, dict) and {'task_id', 'start_decision', 'accepted_result_seq'} <= set(item)
            for item in decisions
        ):
            raise _PermanentError('invalid_response', 'the controller reconcile response has invalid decisions')
        recorded = {item['task_id']: item for item in decisions}
        for task_id in self.assignments.ids():
            decision = recorded.get(task_id)
            if decision is not None and decision.get('termination_update_accepted') is True:
                self.assignments.drop(task_id)
            elif not self.assignments.task(task_id).get('resolved'):
                if decision is None:
                    self.assignments.drop(task_id)
                else:
                    self._follow_decision(task_id, decision)

    def _follow_decision(self, task_id: str, decision: dict[str, object]) -> None:
        if decision.get('resolved') is True:
            self._resolve(task_id, decision)
            return
        task = self.assignments.task(task_id)
        if self._follow_cancel(task_id, task, decision):
            return
        self._follow_result_or_start(task_id, task, decision)

    def _follow_cancel(self, task_id: str, task: dict[str, Any], decision: dict[str, object]) -> bool:
        state = task['state']
        if decision.get('cancel_requested') is not True:
            return False
        if state == 'stopping' or _ended(task):
            return False
        if state == 'start_pending' and decision['start_decision'] == 'denied':
            self._ask_to_start(task_id)
        else:
            self._cancel_task(task_id)
        return True

    def _follow_result_or_start(self, task_id: str, task: dict[str, Any], decision: dict[str, object]) -> None:
        state = task['state']
        accepted = decision['accepted_result_seq'] is not None or task.get('result_accepted') is True
        if accepted and 'result' in task:
            self.assignments.update(task_id, result_accepted=True)
            self._settle_result(task_id)
            return
        if 'result' in task:
            self._report(task_id)
            return
        if state == 'stopping':
            return
        if state == 'start_pending':
            if decision['start_decision'] == 'granted':
                # The grant never arrived, so nothing was started.
                self._end_unstarted(task_id, state='failed', reason='grant_lost')
            else:
                # Reuse the start ID to recover the original refusal if the controller already saw this request.
                self._ask_to_start(task_id)

    def _resolve(self, task_id: str, decision: dict[str, object]) -> None:
        task = self.assignments.task(task_id)
        if task.get('started_at') is None:
            # A task that was never started has no process to confirm.
            self.assignments.drop(task_id)
            return
        changes: dict[str, object] = {'resolved': True, 'crash_pending': False}
        if not task.get('confirmed_at'):
            result = task.get('result')
            if isinstance(result, dict) and result.get('termination') == 'confirmed':
                # The exit is already over, so the slot stays free and the next reconcile says so again.
                changes['confirmed_at'] = result['observed_at']
            else:
                changes['confirm_due_at'] = _time_after(constants.RESOLVED_CONFIRM_SECONDS)
        if decision.get('accepted_result_seq') is not None:
            changes['result_accepted'] = True
        self.assignments.update(task_id, **changes)

    def _cancel_task(self, task_id: str) -> None:
        task = self.assignments.task(task_id)
        state = task['state']
        if state in ('waiting', 'start_pending'):
            self._end_unstarted(task_id, state='canceled', reason='cancel')
            return
        if state != 'running':
            return
        unconfirmed = read_scene(self.paths) == 'stop-unconfirmed'
        self.assignments.update(
            task_id,
            state='stopping',
            seq=task['seq'] + 1,
            stop_due_at=_time_after(constants.STOP_RESULT_SECONDS),
            stop_unconfirmed=unconfirmed,
        )
        self._progress(
            task_id,
            stage='stop',
            reason='cancel',
            started_at=task['started_at'],
            applied_config_version=task['job_spec']['config_version'],
        )

    def _handle_cancel_request(self, frame: dict[str, object]) -> None:
        body = frame.get('body')
        if not isinstance(body, dict):
            self._reply(frame, error='invalid_request')
            return
        task_id = body.get('task_id')
        attempt_id = body.get('attempt_id')
        dispatch_gen = body.get('dispatch_gen')
        if (
            not isinstance(task_id, str)
            or not isinstance(attempt_id, str)
            or not isinstance(dispatch_gen, int)
            or isinstance(dispatch_gen, bool)
        ):
            self._reply(frame, error='invalid_request')
            return
        task = self.assignments.task(task_id) if task_id in self.assignments.ids() else None
        if task is None or (task['attempt_id'], task['dispatch_gen']) != (attempt_id, dispatch_gen):
            finished = self.assignments.finished(task_id)
            if finished is not None and (finished.get('attempt_id'), finished.get('dispatch_gen')) == (
                attempt_id,
                dispatch_gen,
            ):
                self._reply(frame, body={'received': True, 'status': 'already_terminal'})
            else:
                self._reply(frame, error='stale_dispatch')
            return
        terminal = bool(task.get('resolved')) or _ended(task)
        reply: dict[str, object] = {'received': True}
        if terminal:
            reply['status'] = 'already_terminal'
        self._reply(frame, body=reply)
        if not terminal and task['state'] != 'stopping':
            self._cancel_task(task_id)

    def _reply(
        self, frame: dict[str, object], *, body: dict[str, object] | None = None, error: str | None = None
    ) -> None:
        if self.respond is None:
            return
        reply: dict[str, object] = {
            'protocol_version': constants.SUPPORTED_PROTOCOL_VERSION,
            'op': frame.get('op'),
            'request_id': frame.get('request_id'),
            'device_id': frame.get('device_id', self.registration.device_id),
            'device_epoch': frame.get('device_epoch', self.registration.device_epoch),
        }
        session_id = frame.get('session_id')
        if isinstance(session_id, str):
            reply['session_id'] = session_id
        if error is not None:
            reply.update({'ok': False, 'error': {'code': error, 'retryable': False}})
        else:
            reply.update({'ok': True, 'body': body})
        self.respond(reply)

    def _ask_to_start(self, task_id: str) -> None:
        task = self.assignments.task(task_id)
        first = task['state'] == 'waiting'
        if first:
            self.assignments.update(
                task_id, state='start_pending', seq=task['seq'] + 1, start_request_id=_new_request_id('tasks.start')
            )
            task = self.assignments.task(task_id)
        body = _named(task_id, task) | {'spec_fingerprint': spec_fingerprint(task['job_spec'])}
        try:
            answer = self._send('tasks.start', body, request_id=task['start_request_id'])
        except _PermanentError as exc:
            if exc.code != 'stale_dispatch':
                raise
            self.assignments.drop(task_id)
            return
        if first and read_scene(self.paths) == 'grant-lost':
            # Simulate a lost grant after the server decides but before the daemon records a start.
            raise _TransientError('grant lost')
        granted = answer.get('granted')
        reason = answer.get('reason')
        if granted is True:
            scene = read_scene(self.paths)
            duration = (
                constants.SLOW_SECONDS if scene in ('slow', 'stop-unconfirmed', 'crash') else constants.EXECUTE_SECONDS
            )
            started_at = _now_text()
            self.assignments.update(
                task_id,
                state='running',
                seq=task['seq'] + 1,
                started_at=started_at,
                execute_seconds=duration,
                crash_pending=False,
            )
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
        outcome = Outcome(state, reason, None, {})
        self._end(task_id, outcome, stage='prepare', producer='daemon', termination='not_started')

    def _report(self, task_id: str) -> None:
        result = self.assignments.task(task_id)['result']
        try:
            if read_scene(self.paths) == 'resend':
                # Simulate a lost acknowledgement by replaying the accepted result unchanged.
                self._send('tasks.result', result)
            self._send('tasks.result', result)
        except _PermanentError as exc:
            if exc.code not in ('stale_dispatch', 'result_conflict'):
                raise
            self.assignments.drop(task_id)
            return
        self.assignments.update(task_id, result_accepted=True)
        self._settle_result(task_id)

    def _settle_result(self, task_id: str) -> None:
        if task_id not in self.assignments.ids():
            return
        task = self.assignments.task(task_id)
        if task.get('resolved'):
            return
        if task.get('files'):
            if not self._upload_files(task_id):
                return
            if task_id not in self.assignments.ids():
                return
            task = self.assignments.task(task_id)
        result = task.get('result')
        if isinstance(result, dict) and result.get('termination') == 'unconfirmed':
            return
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
        task = self.assignments.task(task_id)
        files = task.get('files')
        if not isinstance(files, dict):
            return True
        remaining = {str(key): str(value) for key, value in files.items()}
        missing = task.get('missing_artifact')
        for artifact_id in self._ordered_artifacts(task['result'], remaining):
            if artifact_id == missing:
                self._fail_artifact(task_id, artifact_id)
            elif not self._upload_artifact(task_id, artifact_id, base64.b64decode(remaining[artifact_id])):
                return False
            del remaining[artifact_id]
            self.assignments.update(task_id, files=remaining)
        return True

    def _fail_artifact(self, task_id: str, artifact_id: str) -> None:
        task = self.assignments.task(task_id)
        body = _named(task_id, task) | {'artifact_id': artifact_id, 'reason': 'file_missing'}
        try:
            self._send('artifacts.fail', body)
        except _PermanentError as exc:
            if exc.code != 'stale_dispatch':
                raise

    def _artifact_state(self, task_id: str, artifact_id: str) -> str | None:
        task = self.assignments.task(task_id)
        body = _named(task_id, task) | {'artifact_id': artifact_id}
        try:
            answer = self._send('artifacts.status', body)
        except _PermanentError:
            return None
        state = answer.get('state')
        return state if isinstance(state, str) else None

    def _wait_retry(self, attempt: int) -> bool:
        delays = constants.FINISH_RETRY_SECONDS
        delay = delays[min(attempt, len(delays) - 1)]
        if self.stop_event is not None:
            return not self.stop_event.wait(float(delay))
        time.sleep(float(delay))
        return True

    def _upload_artifact(self, task_id: str, artifact_id: str, data: bytes) -> bool:  # ruff:ignore[complex-structure]
        base = _named(task_id, self.assignments.task(task_id)) | {'artifact_id': artifact_id}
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
                    if not self._wait_retry(retry):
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
