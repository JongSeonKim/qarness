"""Profile-local state, scene and lock files for the mock daemon."""

import fcntl
import json
import os
import re
import tempfile

from contextlib import AbstractContextManager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Self
from uuid import UUID, uuid4

from qarness_mock_daemon.constants import DEFAULT_SCENE, SCENES
from qarness_mock_daemon.errors import MockDaemonError, ProfileLockedError

_BASE_DIR = '.qarness-mock-daemon'
_STATE_FILE = 'state.json'
_SCENE_FILE = 'scene'
_LOCK_FILE = 'lock'
_DAEMON_FILE = 'daemon.lock'
_STATUS_FILE = 'status.json'
_LOG_FILE = 'daemon.log'
_PROFILE_PATTERN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,57}$')


@dataclass(frozen=True, slots=True)
class ProfilePaths:
    directory: Path
    state: Path
    scene: Path
    lock: Path
    daemon: Path
    status: Path
    log: Path


def validate_profile(profile: str) -> str:
    if not _PROFILE_PATTERN.fullmatch(profile):
        raise MockDaemonError('profile names use letters, digits, dot, dash or underscore')
    return profile


def profile_paths(profile: str, *, home: Path | None = None) -> ProfilePaths:
    profile = validate_profile(profile)
    base = (home or Path.home()) / _BASE_DIR
    directory = base / profile
    return ProfilePaths(
        directory=directory,
        state=directory / _STATE_FILE,
        scene=directory / _SCENE_FILE,
        lock=directory / _LOCK_FILE,
        daemon=directory / _DAEMON_FILE,
        status=directory / _STATUS_FILE,
        log=directory / _LOG_FILE,
    )


def _secure_directory(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if directory.parent.name == _BASE_DIR:
        directory.parent.chmod(0o700)
    directory.chmod(0o700)


class ProfileLock(AbstractContextManager['ProfileLock']):
    def __init__(self, paths: ProfilePaths) -> None:
        self.paths = paths
        self._fd: int | None = None

    def __enter__(self) -> Self:
        _secure_directory(self.paths.directory)
        fd = os.open(self.paths.lock, os.O_CREAT | os.O_RDWR, 0o600)
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise ProfileLockedError('the profile is already in use') from None
        self._fd = fd
        return self

    def __exit__(self, *_exc_info: object) -> None:
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None


def load_state(paths: ProfilePaths) -> dict[str, Any]:
    try:
        raw = paths.state.read_text(encoding='utf-8')
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise MockDaemonError('the state file could not be read') from exc
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MockDaemonError('the state file is not valid JSON') from exc
    if not isinstance(parsed, dict):
        raise MockDaemonError('the state file must contain a JSON object')
    return parsed


def write_state(paths: ProfilePaths, state: dict[str, Any]) -> None:
    _atomic_write(paths, paths.state, json.dumps(state, ensure_ascii=False, indent=2) + '\n')


def read_status(paths: ProfilePaths) -> dict[str, Any]:
    """What the background daemon last said about itself; empty when it has said nothing readable."""
    try:
        parsed = json.loads(paths.status.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def write_status(paths: ProfilePaths, status: dict[str, Any]) -> None:
    _atomic_write(paths, paths.status, json.dumps(status, ensure_ascii=False) + '\n')


def persistent_device_id(paths: ProfilePaths, state: dict[str, Any]) -> str:
    candidate = state.get('device_id')
    if isinstance(candidate, str):
        try:
            if UUID(candidate).version == 4:
                return candidate
        except ValueError:
            pass
    device_id = str(uuid4())
    state['device_id'] = device_id
    write_state(paths, state)
    return device_id


class Assignments:
    """The work one registration was given, kept across restarts until the registration changes."""

    def __init__(self, paths: ProfilePaths, state: dict[str, Any], owner: list[object]) -> None:
        self._paths = paths
        self._state = state
        saved = state.get('assignments')
        kept = saved if isinstance(saved, dict) and saved.get('owner') == owner else None
        tasks = kept.get('tasks') if kept is not None else None
        finished = kept.get('finished') if kept is not None else None
        self._owner = owner
        self._tasks: dict[str, dict[str, Any]] = dict(tasks) if isinstance(tasks, dict) else {}
        self._finished: dict[str, dict[str, object]] = dict(finished) if isinstance(finished, dict) else {}

    def held(self) -> list[dict[str, object]]:
        """Each task as a claim or a reconcile reports it."""
        return [
            {
                'task_id': task_id,
                'attempt_id': task['attempt_id'],
                'dispatch_gen': task['dispatch_gen'],
                'state': task['state'],
                'seq': task['seq'],
                'spec_fingerprint': spec_fingerprint(task['job_spec']),
            }
            for task_id, task in self._tasks.items()
            if not task.get('resolved')
        ]

    def ids(self) -> list[str]:
        return list(self._tasks)

    def task(self, task_id: str) -> dict[str, Any]:
        return dict(self._tasks[task_id])

    def finished(self, task_id: str) -> dict[str, object] | None:
        entry = self._finished.get(task_id)
        return dict(entry) if isinstance(entry, dict) else None

    def keep(self, assignment: dict[str, Any]) -> None:
        """Store a task that was given and has not been asked to start."""
        task = {key: assignment[key] for key in ('attempt_id', 'dispatch_gen', 'job_spec')}
        self._tasks[assignment['task_id']] = task | {'state': 'waiting', 'seq': 1}
        self._finished.pop(assignment['task_id'], None)
        self._save()

    def update(self, task_id: str, **changes: object) -> None:
        self._tasks[task_id] = self._tasks[task_id] | changes
        self._save()

    def drop(self, task_id: str) -> None:
        task = self._tasks.pop(task_id)
        self._finished[task_id] = {
            'attempt_id': task['attempt_id'],
            'dispatch_gen': task['dispatch_gen'],
        }
        self._save()

    def _save(self) -> None:
        self._state['assignments'] = {'owner': self._owner, 'tasks': self._tasks, 'finished': self._finished}
        write_state(self._paths, self._state)


def spec_fingerprint(job_spec: dict[str, Any]) -> str:
    """The contract's fingerprint of a specification, with the execution role filled in."""
    spec = {'role': 'exec'} | job_spec
    encoded = json.dumps(spec, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return sha256(encoded).hexdigest()


def read_scene(paths: ProfilePaths) -> str:
    try:
        value = paths.scene.read_text(encoding='utf-8').strip()
    except FileNotFoundError:
        return DEFAULT_SCENE
    except OSError as exc:
        raise MockDaemonError('the scene file could not be read') from exc
    if value not in SCENES:
        raise MockDaemonError('the selected scene is not supported')
    return value


def write_scene(paths: ProfilePaths, scene: str) -> None:
    if scene not in SCENES:
        raise MockDaemonError('the selected scene is not supported')
    _atomic_write(paths, paths.scene, scene)


def reset_profile(paths: ProfilePaths) -> None:
    for name in (_STATE_FILE, _SCENE_FILE, _STATUS_FILE):
        try:
            (paths.directory / name).unlink()
        except FileNotFoundError:
            pass
    for leftover in paths.directory.glob('.tmp-*'):
        try:
            leftover.unlink()
        except FileNotFoundError:
            pass


def _atomic_write(paths: ProfilePaths, target: Path, content: str) -> None:
    _secure_directory(paths.directory)
    fd, temporary = tempfile.mkstemp(prefix='.tmp-', dir=paths.directory)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        target.chmod(0o600)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
