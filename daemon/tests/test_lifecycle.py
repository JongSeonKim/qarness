import base64
import fcntl
import hashlib
import json
import socket

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast
from urllib.parse import unquote

import pytest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from qarness_daemon import startup, trust
from qarness_daemon.cli import main
from qarness_exec.engine import Engine, EngineError
from qarness_release.anchors import spki_sha256
from qarness_release.canonical import canonical_bytes

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


_ROLES = ('daemon', 'tc', 'review')
_OWNER = 'd' * 64
_IMAGE_IDS = {role: f'sha256:{digit * 64}' for role, digit in zip(_ROLES, 'abc', strict=True)}
_START = [
    'daemon',
    'start',
    '--origin',
    'https://qarness.example',
    '--host-os',
    'macOS',
    '--runtime',
    'docker_desktop',
]


class FakeEngine(Engine):
    def __init__(self, refs: dict[str, str]) -> None:
        super().__init__('unix:///unused')
        self.requests: list[tuple[str, str]] = []
        self.created: list[dict[str, object]] = []
        self.workers: dict[str, dict[str, object]] = {}
        self.terminated: set[str] = set()
        self.images: dict[str, dict[str, object]] = {
            refs[role]: {
                'Os': 'linux',
                'Architecture': 'arm64',
                'Id': _IMAGE_IDS[role],
                'Config': {'Labels': {'org.qarness.role': role}},
            }
            for role in _ROLES
        }
        self.own: dict[str, object] = {
            'Id': _OWNER,
            'Image': _IMAGE_IDS['daemon'],
            'Config': {'Image': refs['daemon']},
        }
        self.expose_protected_path = False
        self.add_worker_mount = False
        self.lose_create_reply = False
        self.names: dict[str, str] = {}

    def request(self, method: str, path: str, body: dict[str, object] | None = None) -> bytes:  # ruff:ignore[complex-structure] (dispatch by Docker endpoint)
        self.requests.append((method, path))
        if path == '/_ping':
            return b'OK'
        if path == f'/containers/{_OWNER[:12]}/json':
            return canonical_bytes(self.own)
        if path.startswith('/images/'):
            ref = unquote(path.removeprefix('/images/').removesuffix('/json'))
            if ref not in self.images:
                raise EngineError('ENGINE_REQUEST_FAILED', 'image missing', status=404)
            return canonical_bytes(self.images[ref])
        if path.startswith('/containers/create?name='):
            assert body is not None
            self.created.append(body)
            worker = f'{len(self.created):064x}'
            self.workers[worker] = body
            self.names[path.split('=')[1]] = worker
            if self.lose_create_reply:
                raise EngineError('ENGINE_UNAVAILABLE', 'create reply lost')
            return canonical_bytes({'Id': worker})

        _, _, target, *parts = path.split('/')
        worker = self.names.get(target.split('?')[0], target.split('?')[0])
        if method == 'DELETE':
            del self.workers[worker]
            return b''
        body = self.workers[worker]
        command = cast('list[str]', body['Cmd'])[0]
        role = str(body['Image']).rsplit('/', 1)[1].split('@')[0]
        action = parts[0].split('?')[0]
        if action == 'json':
            return canonical_bytes({
                'Config': {k: body[k] for k in ('User', 'Image', 'Labels')},
                'HostConfig': body['HostConfig'],
                'Image': _IMAGE_IDS[role],
                'Mounts': [{'Destination': '/state/keys'}] if self.add_worker_mount else [],
            })
        if action == 'start':
            return b''
        if action == 'kill':
            assert command == 'hold' and path.endswith('?signal=SIGTERM')
            self.terminated.add(worker)
            return b''
        if action == 'wait':
            assert command != 'hold' or worker in self.terminated
            return canonical_bytes({'StatusCode': int(command == '-c' and not self.expose_protected_path)})
        if action == 'logs':
            output = (
                canonical_bytes({'role': role, 'worker_protocol': '1.0.0'}) if command == 'identify' else b'holding\n'
            )
            return b'\x01\0\0\0' + len(output).to_bytes(4, 'big') + output
        raise AssertionError(f'unexpected request: {method} {path}')


@dataclass
class Installation:
    path: Path
    refs: dict[str, str]
    engine: FakeEngine
    signer: Ed25519PrivateKey = field(default_factory=Ed25519PrivateKey.generate)
    channel: str = 'test'
    key_id: str = 'test-r4b1'

    def args(self, **overrides: str) -> list[str]:
        options = {
            'anchors': str(self.path / 'anchors.json'),
            'channel': self.channel,
            'expect-key-id': self.key_id,
            'expect-spki-sha256': spki_sha256(self.signer.public_key()),
            'expect-manifest-sha256': hashlib.sha256((self.path / 'release.json').read_bytes()).hexdigest(),
        } | overrides
        return [*_START, *(item for key, value in options.items() for item in (f'--{key}', value))]

    def anchor(self) -> dict[str, str]:
        return {
            'key_id': self.key_id,
            'spki_sha256': spki_sha256(self.signer.public_key()),
            'public_key_pem': self.signer
            .public_key()
            .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
            .decode('ascii'),
        }

    def write(self) -> None:
        (self.path / 'anchors.json').write_bytes(canonical_bytes({'keys': [self.anchor()]}))
        manifest = canonical_bytes({
            'channel': self.channel,
            'linux_platform': 'linux/arm64',
            'images': self.refs,
        })
        (self.path / 'release.json').write_bytes(manifest)
        signature = base64.urlsafe_b64encode(self.signer.sign(manifest)).decode('ascii').rstrip('=')
        (self.path / 'release.sig').write_bytes(canonical_bytes({'key_id': self.key_id, 'signature': signature}))


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Installation:
    """Build a signed installation and replace the local engine with a fake."""
    for variable, filename in {
        'QARNESS_RELEASE_MANIFEST': 'release.json',
        'QARNESS_RELEASE_SIGNATURE': 'release.sig',
        'QARNESS_JOURNAL_DIR': '',
    }.items():
        monkeypatch.setenv(variable, str(tmp_path / filename))
    monkeypatch.setattr(socket, 'gethostname', lambda: _OWNER[:12])
    refs = {
        role: f'ghcr.io/jongseonkim/qarness-runner/test/{role}@sha256:{digit * 64}'
        for role, digit in zip(_ROLES, '123', strict=True)
    }
    engine = FakeEngine(refs)
    setup = Installation(tmp_path, refs, engine)
    setup.write()
    engine.own['Args'] = setup.args()
    monkeypatch.setattr(Engine, 'from_env', lambda: engine)
    return setup


@pytest.mark.parametrize(
    ('case', 'code'),
    [
        ('bad signature', 'SIGNATURE_INVALID'),
        ('non-canonical', 'NON_CANONICAL'),
        ('expected channel', 'CHANNEL_MISMATCH'),
        ('image channel', 'IMAGE_REF_INVALID'),
        ('wrong manifest hash', 'MANIFEST_NOT_APPROVED'),
        ('wrong origin', 'ORIGIN_INVALID'),
        ('wrong runtime', 'RUNTIME_INVALID'),
        ('wrong repo', 'IMAGE_REF_INVALID'),
        ('tag', 'IMAGE_REF_INVALID'),
        ('role swap', 'IMAGE_REF_INVALID'),
        ('duplicate digest', 'IMAGE_REF_INVALID'),
        ('missing ref', 'IMAGE_REF_INVALID'),
        ('missing image', 'IMAGE_REF_INVALID'),
        ('wrong platform', 'IMAGE_REF_INVALID'),
        ('wrong role label', 'IMAGE_REF_INVALID'),
        ('wrong daemon ref', 'IMAGE_REF_INVALID'),
        ('wrong daemon image ID', 'IMAGE_REF_INVALID'),
        ('daemon index descriptor', 'IMAGE_REF_INVALID'),
    ],
)
def test_start_rejects_invalid_installation(  # ruff:ignore[complex-structure] (set up independent rejection cases)
    install: Installation,
    capsys: pytest.CaptureFixture[str],
    case: str,
    code: str,
) -> None:
    """Reject invalid installation metadata before starting or opening the journal."""
    match case:
        case 'bad signature':
            manifest = install.path / 'release.json'
            manifest.write_bytes(manifest.read_bytes().replace(b'arm64', b'amd64'))
        case 'non-canonical':
            manifest = install.path / 'release.json'
            manifest.write_bytes(manifest.read_bytes() + b'\n')
        case 'expected channel':
            install.key_id = 'release-r4b1'
            install.write()
        case 'image channel':
            install.refs['tc'] = install.refs['tc'].replace('/test/', '/production/')
            install.write()
        case 'wrong origin' | 'wrong runtime' | 'wrong manifest hash':
            pass
        case 'wrong repo':
            install.refs['tc'] = install.refs['tc'].replace('ghcr.io', 'localhost')
            install.write()
        case 'tag':
            install.refs['tc'] = install.refs['tc'].split('@')[0] + ':latest'
            install.write()
        case 'role swap':
            install.refs['tc'], install.refs['review'] = install.refs['review'], install.refs['tc']
            install.write()
        case 'duplicate digest':
            install.refs['review'] = install.refs['tc'].replace('/tc@', '/review@')
            install.write()
        case 'missing ref':
            del install.refs['tc']
            install.write()
        case 'missing image':
            del install.engine.images[install.refs['tc']]
        case 'wrong platform':
            install.engine.images[install.refs['review']]['Architecture'] = 'amd64'
        case 'wrong role label':
            install.engine.images[install.refs['review']]['Config'] = {'Labels': {'org.qarness.role': 'tc'}}
        case 'wrong daemon ref':
            install.engine.own['Config'] = {'Image': install.refs['daemon'][:-1] + 'f'}
        case 'wrong daemon image ID':
            install.engine.own['Image'] = _IMAGE_IDS['tc']
        case 'daemon index descriptor':
            install.engine.own['ImageManifestDescriptor'] = {
                'digest': install.refs['daemon'].split('@')[1],
                'mediaType': 'application/vnd.oci.image.index.v1+json',
            }
        case _:
            pytest.fail(f'unknown rejection case {case}')

    match case:
        case 'expected channel':
            args = install.args(channel='production')
        case 'wrong manifest hash':
            args = install.args(**{'expect-manifest-sha256': '0' * 64})
        case _:
            args = install.args()
    if case == 'wrong origin':
        args[3] = 'http://qarness.example'
    if case == 'wrong runtime':
        args[7] = 'docker_rootless'
    assert main(args) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith(f'error {code}: ')
    assert not captured.out
    assert not (install.path / 'daemon.jsonl').exists()


def test_journal_lock_and_append(
    install: Installation, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Enforce exclusive journal access and append records across starts."""
    events: list[str] = []

    def idle(_checked: startup.CheckedRelease) -> None:
        with (install.path / 'daemon.lock').open('a') as lock, pytest.raises(BlockingIOError):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        events.append('idle')

    monkeypatch.setattr(startup, '_idle', idle)
    with (install.path / 'daemon.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert main(install.args()) == 1
        assert capsys.readouterr().err.startswith('error JOURNAL_LOCKED: ')
    for _ in range(2):
        assert main(install.args()) == 0

    assert events == ['idle', 'idle']
    lines = (install.path / 'daemon.jsonl').read_text().splitlines()
    assert [json.loads(line)['event'] for line in lines] == ['start', 'stop', 'start', 'stop']


@pytest.fixture
def skip_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep startup tests from entering the daemon idle loop."""

    def idle(_checked: startup.CheckedRelease) -> None:
        pass

    monkeypatch.setattr(startup, '_idle', idle)


@pytest.mark.parametrize(
    ('case', 'code'),
    [
        ('missing file', 'TRUST_CONFIG_INVALID'),
        ('missing arg', 'TRUST_CONFIG_INVALID'),
        ('malformed SPKI arg', 'TRUST_CONFIG_INVALID'),
        ('malformed anchor', 'TRUST_CONFIG_INVALID'),
        ('duplicate JSON key', 'TRUST_CONFIG_INVALID'),
        ('multiple keys', 'TRUST_CONFIG_INVALID'),
        ('duplicate keys', 'TRUST_CONFIG_INVALID'),
        ('no keys', 'TRUST_CONFIG_INVALID'),
        ('anchor key ID', 'TRUST_PIN_MISMATCH'),
        ('expected key ID', 'TRUST_PIN_MISMATCH'),
        ('signature key ID', 'TRUST_PIN_MISMATCH'),
        ('computed fingerprint', 'TRUST_PIN_MISMATCH'),
        ('claimed fingerprint', 'TRUST_PIN_MISMATCH'),
        ('expected fingerprint', 'TRUST_PIN_MISMATCH'),
        ('test key ID', 'TEST_KEY_IN_PRODUCTION'),
        ('renamed test key', 'TEST_KEY_IN_PRODUCTION'),
    ],
)
def test_startup_trust_fails_before_engine_access(  # ruff:ignore[complex-structure] (set up independent rejection cases)
    install: Installation,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
    code: str,
) -> None:
    """Reject invalid trust inputs before reaching the engine or locking the journal."""
    anchor_path = install.path / 'anchors.json'
    signature_path = install.path / 'release.sig'
    args = install.args()
    anchor = install.anchor()
    match case:
        case 'missing file':
            anchor_path.unlink()
            signature_path.unlink()
        case 'missing arg':
            del args[8:10]
        case 'malformed SPKI arg':
            args = install.args(**{'expect-spki-sha256': 'F' * 64})
        case 'malformed anchor':
            anchor_path.write_bytes(canonical_bytes({'keys': [anchor | {'public_key_pem': 'none'}]}))
        case 'duplicate JSON key':
            anchor_path.write_bytes(b'{"keys":[],"keys":[]}')
        case 'multiple keys':
            anchor_path.write_bytes(canonical_bytes({'keys': [anchor, anchor | {'key_id': 'other'}]}))
        case 'duplicate keys':
            anchor_path.write_bytes(canonical_bytes({'keys': [anchor, anchor]}))
        case 'no keys':
            anchor_path.write_bytes(b'{"keys":[]}')
        case 'anchor key ID':
            anchor_path.write_bytes(canonical_bytes({'keys': [anchor | {'key_id': 'other'}]}))
        case 'expected key ID':
            args = install.args(**{'expect-key-id': 'other'})
        case 'signature key ID':
            signature_path.write_bytes(signature_path.read_bytes().replace(b'test-r4b1', b'other'))
        case 'computed fingerprint':
            other_pem = (
                Ed25519PrivateKey
                .generate()
                .public_key()
                .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
                .decode('ascii')
            )
            anchor_path.write_bytes(canonical_bytes({'keys': [anchor | {'public_key_pem': other_pem}]}))
        case 'claimed fingerprint':
            anchor_path.write_bytes(canonical_bytes({'keys': [anchor | {'spki_sha256': '0' * 64}]}))
        case 'expected fingerprint':
            args = install.args(**{'expect-spki-sha256': '0' * 64})
        case 'test key ID':
            args = install.args(channel='production')
        case 'renamed test key':
            install.key_id = 'renamed'
            install.write()
            monkeypatch.setattr(trust, '_TEST_RELEASE_SPKI', anchor['spki_sha256'])
            args = install.args(channel='production')
        case _:
            pytest.fail(f'unknown trust case {case}')

    assert main(args) == 1
    output = capsys.readouterr()
    assert not output.out
    assert output.err.startswith(f'error {code}: ')
    assert install.engine.requests == []
    assert not (install.path / 'daemon.lock').exists()


def test_selftest_creates_isolated_workers_and_cleans_up(
    install: Installation, skip_idle: None, capsys: pytest.CaptureFixture[str]
) -> None:
    """Run both worker roles with isolated settings and clean up their containers."""
    assert main(install.args()) == 0
    assert main(['daemon', 'selftest']) == 0
    output = capsys.readouterr()
    assert [json.loads(line) for line in output.out.splitlines()] == [
        {'role': 'tc', 'ok': True},
        {'role': 'review', 'ok': True},
    ]
    assert not output.err
    assert len(install.engine.created) == 6
    for role, offset in (('tc', 0), ('review', 3)):
        for index, command in enumerate(('identify', '-c', 'hold')):
            body = install.engine.created[offset + index]
            assert body['Image'] == install.refs[role]
            assert body['User'] == '10001:10001'
            assert body['Labels'] == {'org.qarness.daemon.instance': _OWNER}
            assert body['HostConfig'] == {
                'NetworkMode': 'none',
                'ReadonlyRootfs': True,
                'CapDrop': ['ALL'],
                'SecurityOpt': ['no-new-privileges'],
                'RestartPolicy': {'Name': 'no', 'MaximumRetryCount': 0},
                'AutoRemove': False,
                'Privileged': False,
                'LogConfig': {'Type': 'json-file'},
            }
            assert 'Env' not in body and 'Volumes' not in body
            assert cast('list[str]', body['Cmd'])[0] == command
            if command == '-c':
                assert body['Entrypoint'] == ['/bin/sh']
    assert len(install.engine.terminated) == 2
    assert not install.engine.workers


@pytest.mark.parametrize(
    ('fault', 'code'),
    [
        ('expose_protected_path', 'WORKER_TEST_FAILED'),
        ('add_worker_mount', 'WORKER_ISOLATION_FAILED'),
        ('lose_create_reply', 'ENGINE_UNAVAILABLE'),
    ],
)
def test_selftest_cleans_up_failed_workers(
    install: Installation,
    skip_idle: None,
    capsys: pytest.CaptureFixture[str],
    fault: str,
    code: str,
) -> None:
    """Remove worker containers even if the selftest fails."""
    assert main(install.args()) == 0
    setattr(install.engine, fault, True)
    assert main(['daemon', 'selftest']) == 1
    results: list[dict[str, object]] = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(result['role'], result['ok'], result['code']) for result in results] == [
        ('tc', False, code),
        ('review', False, code),
    ]
    if fault == 'add_worker_mount':
        assert all(not path.endswith('/start') for _, path in install.engine.requests)
    assert not install.engine.workers


def test_selftest_reuses_running_daemons_approval(
    install: Installation, skip_idle: None, capsys: pytest.CaptureFixture[str]
) -> None:
    """Use the running daemon approval when executing selftest separately."""
    assert main(install.args()) == 0
    install.refs['tc'] = install.refs['tc'][:-1] + 'f'
    install.write()

    assert main(['daemon', 'selftest']) == 1
    output = capsys.readouterr()
    assert not output.out
    assert output.err.startswith('error MANIFEST_NOT_APPROVED: ')
    assert install.engine.created == []
