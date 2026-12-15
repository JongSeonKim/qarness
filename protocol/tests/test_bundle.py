import base64
import json
import os
import shutil

from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from jsonschema import Draft202012Validator

from protocol.contracts.tooling.bundle import DEFAULT_BUNDLE, SCHEMA, SUMS, verify
from qarness_protocol.canonical import canonical_bytes, manifest_sha256
from qarness_protocol.errors import ErrorCode, ReleaseError
from qarness_protocol.images import verify_image_evidence
from qarness_protocol.release import CONTRACT_SHA256, PROTOCOL_VERSION, verify_manifest
from qarness_protocol.schema import validator

if TYPE_CHECKING:
    from qarness_protocol.channel import Channel

pytestmark = pytest.mark.unit


@pytest.fixture(scope='module')
def candidate() -> tuple[Path, str]:
    """Verify the same-run artifact, or the tracked bundle in local tests."""
    path = Path(os.environ.get('QARNESS_CONTRACT_BUNDLE', DEFAULT_BUNDLE))
    digest = verify(path, os.environ.get('EXPECTED_CONTRACT_SHA256'))
    assert digest == CONTRACT_SHA256
    assert _read(path, SCHEMA)['$defs']['Release']['properties']['protocol']['const'] == PROTOCOL_VERSION
    return path, digest


def _read(path: Path, name: str) -> Any:
    return json.loads((path / name).read_bytes())


@pytest.fixture(scope='module')
def approved_channel(candidate: tuple[Path, str]) -> Channel:
    """Take the expected channel from the release fixture, independent of the OCI reference."""
    path, _ = candidate
    return _read(path, 'vectors/fixtures.json')['release']['release']['channel']


@pytest.mark.parametrize('mutation', ['missing', 'extra', 'tampered', 'duplicate', 'order'])
def test_rejects_invalid_checksum_list(candidate: tuple[Path, str], tmp_path: Path, mutation: str) -> None:
    """Reject missing, extra, altered, duplicated, or out-of-order checksum entries."""
    source, digest = candidate
    path = tmp_path / '1.0.0'
    shutil.copytree(source, path)
    sums = path / SUMS
    match mutation:
        case 'missing':
            (path / SCHEMA).unlink()
        case 'extra':
            (path / 'release.json').touch()
        case 'tampered':
            (path / SCHEMA).write_bytes(b'{}')
        case 'duplicate':
            lines = sums.read_bytes().splitlines(keepends=True)
            sums.write_bytes(lines[0] + b''.join(lines))
        case 'order':
            sums.write_bytes(b''.join(reversed(sums.read_bytes().splitlines(keepends=True))))
    with pytest.raises(ValueError, match='do not match SHA256SUMS'):
        verify(path, digest)


def test_schema_and_canonical_vectors(candidate: tuple[Path, str]) -> None:
    """Validate the transitive daemon schemas and canonical release and heartbeat fixture bytes."""
    path, _ = candidate
    schemas = _read(path, SCHEMA)
    Draft202012Validator.check_schema(schemas)
    for name, accepted, payload in _read(path, 'vectors/schema.json'):
        assert validator(schemas, name).is_valid(payload) == accepted, name
    for payload in _read(path, 'vectors/canonical.json'):
        raw = canonical_bytes(payload)
        assert raw == canonical_bytes(dict(reversed(payload.items())))
        assert manifest_sha256(payload) == sha256(raw).hexdigest()
    assert (
        not {'Challenge', 'SignedRequest', 'SessionProof', 'Signature', 'Setup', 'ConsoleView'}
        & schemas['$defs'].keys()
    )


def test_manifest_and_release_file_vectors(candidate: tuple[Path, str], approved_channel: Channel) -> None:
    """Check the byte-level OCI evidence and exact release artifact members."""
    path, _ = candidate
    for vector in _read(path, 'vectors/manifest.json'):
        fields = vector['input']
        config = None if fields['config_b64'] is None else base64.b64decode(fields['config_b64'], validate=True)
        try:
            verify_image_evidence(
                fields['reference'],
                base64.b64decode(fields['manifest_b64'], validate=True),
                config,
                fields['linux_platform'],
                vector['role'],
                channel=approved_channel,
            )
        except ReleaseError:
            assert not vector['accept'], vector['id']
        else:
            assert vector['accept'], vector['id']
    files = _read(path, 'vectors/release-files.json')
    for accepted, names in files['cases']:
        assert (sorted(names) == sorted(files['names'])) == accepted


def _manifest_fields(raw: bytes, pin: str | None, target: Path, channel: str = 'test') -> dict[str, object]:
    selected = cast('Channel', channel)
    if os.environ.get('QARNESS_CONTRACT_CONSUMER') == 'daemon':
        from qarness_daemon.trust import verify_approved_release

        target.write_bytes(raw)
        return verify_approved_release(target, pin, selected).fields
    return verify_manifest(raw, pin, selected).fields


def test_actual_candidate_release_trust(candidate: tuple[Path, str], tmp_path: Path) -> None:
    """Reject altered and unapproved releases against the recomputed candidate digest."""
    path, digest = candidate
    vectors = _read(path, 'vectors/release.json')
    base = _read(path, 'vectors/fixtures.json')['release']['release'] | {'contract_sha256': digest}
    original, updated = (canonical_bytes(doc) for doc in (base, base | {'runner_release': '1.0.1'}))
    pin = sha256(original).hexdigest()
    next_pin = sha256(updated).hexdigest()
    cases: dict[str, tuple[bytes, str | None]] = {
        'intact': (original, pin),
        's11_only': (original, None),
        'wrong_pin': (original, '0' * 64),
        'changed_bytes': (original + b'\n', pin),
        'approved_update': (updated, next_pin),
        'unapproved_update': (updated, pin),
        'disabled': (original, pin),
    }
    images = base['images']
    for name, changes in (
        ('wrong_platform', {'linux_platform': 'linux/amd64'}),
        ('wrong_protocol', {'protocol': '1.1.0'}),
        ('wrong_contract', {'contract_sha256': '0' * 64}),
        ('changed_role', {'images': {**images, 'tc': images['review'], 'review': images['tc']}}),
    ):
        raw = canonical_bytes(base | changes)
        cases[name] = raw, sha256(raw).hexdigest()
    assert cases.keys() == {name for name, _ in vectors['cases']}
    for name, expected in vectors['cases']:
        raw, local_pin = cases[name]
        record = base if name not in ('approved_update', 'unapproved_update') else json.loads(updated)
        observed = {'manifest_sha256': sha256(raw).hexdigest()}
        approved = {**record, 'manifest_sha256': manifest_sha256(record)}
        try:
            fields = _manifest_fields(raw, local_pin, tmp_path / 'release.json')
        except ReleaseError as error:
            if name == 'wrong_contract':
                assert error.code == ErrorCode.MALFORMED
            actual = False
        else:
            assert name != 'wrong_contract', 'the verifier must reject a manifest for another contract'
            observed.update(fields)
            actual = name != 'disabled' and all(observed[key] == approved[key] for key in vectors['allowlist'])
        assert actual == expected, name


def test_release_schema_vectors_through_consumer(candidate: tuple[Path, str], tmp_path: Path) -> None:
    """Run the generated Release cases through the actual runtime verifier."""
    path, digest = candidate
    fixture = _read(path, 'vectors/fixtures.json')['release']['release']
    for name, accepted, payload in _read(path, 'vectors/schema.json'):
        if name != 'Release':
            continue
        if payload.get('contract_sha256') == fixture['contract_sha256']:
            payload = {**payload, 'contract_sha256': digest}
        raw = canonical_bytes(payload)
        pin = sha256(raw).hexdigest()
        channel = 'production' if payload['channel'] == 'production' else 'test'
        try:
            result = _manifest_fields(raw, pin, tmp_path / 'release.json', channel)
        except ReleaseError:
            assert not accepted, payload
        else:
            assert accepted and result == payload, payload


@pytest.mark.parametrize('change', [('ghcr.io/', 'other.invalid/'), ('/tc@', '/review@')])
def test_image_evidence_rejects_a_different_repository_or_role(
    candidate: tuple[Path, str], change: tuple[str, str], approved_channel: Channel
) -> None:
    """Reject a changed reference even when the original OCI bytes still match its digest."""
    path, _ = candidate
    evidence = _read(path, 'vectors/manifest.json')[0]['input']
    ref = evidence['reference'].replace(*change)
    assert ref != evidence['reference']
    with pytest.raises(ReleaseError) as caught:
        verify_image_evidence(
            ref,
            base64.b64decode(evidence['manifest_b64'], validate=True),
            base64.b64decode(evidence['config_b64'], validate=True),
            evidence['linux_platform'],
            'tc',
            channel=approved_channel,
        )
    assert caught.value.code == ErrorCode.IMAGE_REF_INVALID


@pytest.mark.parametrize(('approved', 'other'), [('test', 'production'), ('production', 'test')])
def test_image_evidence_rejects_a_different_channel(
    candidate: tuple[Path, str], approved: Channel, other: Channel
) -> None:
    """Verify that changing only the reference channel invalidates otherwise matching evidence."""
    path, _ = candidate
    vector = _read(path, 'vectors/manifest.json')[0]
    evidence = vector['input']
    manifest = base64.b64decode(evidence['manifest_b64'], validate=True)
    config = base64.b64decode(evidence['config_b64'], validate=True)
    platform, role = evidence['linux_platform'], vector['role']
    approved_ref = evidence['reference'].replace('/test/', f'/{approved}/')
    changed_ref = approved_ref.replace(f'/{approved}/', f'/{other}/')

    verify_image_evidence(approved_ref, manifest, config, platform, role, channel=approved)
    with pytest.raises(ReleaseError) as caught:
        verify_image_evidence(changed_ref, manifest, config, platform, role, channel=approved)
    assert caught.value.code == ErrorCode.IMAGE_REF_INVALID


def test_http_vectors(candidate: tuple[Path, str]) -> None:
    """Require the D routes, required headers and approved manifest digest."""
    path, _ = candidate
    http = _read(path, 'http.json')
    fixed = _read(path, 'vectors/fixtures.json')['device']['digest']
    headers = http['headers']
    assert all(' D/' in route['route'] and 409 in route['status'] for route in http['routes'])
    assert all('purpose' not in route for route in http['routes'])
    for version, digest, status, code in _read(path, 'vectors/http.json'):
        valid = (
            Draft202012Validator(headers['X-Qarness-Protocol']).is_valid(version)
            and Draft202012Validator(headers['X-Qarness-Release']).is_valid(digest)
            and digest == fixed
        )
        reject = http['update_required']
        assert ((201, None) if valid else (reject['status'], reject['code'])) == (status, code)


def test_pairing_and_token_vectors(candidate: tuple[Path, str]) -> None:
    """Verify the modeled approval window, claim status and token lifetime from E01."""
    path, _ = candidate
    http = _read(path, 'http.json')
    timing = http['timing_seconds']
    state = _read(path, 'vectors/state.json')
    validation = http['request_validation']
    for age, allowed in state['approval_window']:
        assert (age < timing['code']) == allowed
    for age, valid, consumed, status, code in state['claims']:
        rules = validation['claim']
        if not valid:
            actual = rules['invalid']
        elif consumed:
            actual = rules['consumed']
        elif age is not None and age >= timing['claim']:
            actual = rules['expired']
        else:
            actual = {'status': rules['pending'] if age is None else 200, 'code': None}
        assert (actual['status'], actual['code']) == (status, code)
    for age, token_state, allowed in state['token_lifetime']:
        assert (token_state == 'active' and 0 <= age < timing['daemon_token']) == allowed


def test_lease_and_cleanup_vectors(candidate: tuple[Path, str]) -> None:
    """Require current lease evidence and a committed replacement in the E01 model."""
    path, _ = candidate
    http = _read(path, 'http.json')
    timing = http['timing_seconds']
    state = _read(path, 'vectors/state.json')
    validation = http['request_validation']
    conflict = http['session']['active_conflict']
    for current, age, count, retry, expected in state['lease_connect']:
        if current == 'conflict':
            actual = conflict['confirmed']
        elif current == 'idle' or age >= timing['offline']:
            actual = 'issued'
        elif current == 'probing' and retry and count >= conflict['old_heartbeats_after_probe']:
            actual = conflict['confirmed']
        else:
            actual = conflict['wait']
        assert actual == expected
    for match, replaced, response, ok in state['cleanup']:
        assert (match and replaced and response == validation['registration_status']['replaced']['state']) == ok


def _heartbeat_cases(cases: list[list[Any]], rules: dict[str, Any]) -> None:
    previous = 0
    saved = None
    for _, seq, body, status, code, update in cases:
        if seq == previous:
            event = 'equal_same' if body == saved else 'equal_different'
        else:
            event = 'higher' if seq > previous else 'lower'
        outcome = rules[event]
        assert (outcome['status'], outcome.get('code'), outcome['update_liveness']) == (status, code, update)
        if update:
            previous, saved = seq, body


def test_heartbeat_and_transition_vectors(candidate: tuple[Path, str]) -> None:
    """Check raw-body replay, recovery and session-state transitions."""
    path, _ = candidate
    http = _read(path, 'http.json')
    state = _read(path, 'vectors/state.json')
    rules = http['request_validation']['heartbeat']
    _heartbeat_cases(state['heartbeat_flow'], rules)
    heartbeat = validator(_read(path, SCHEMA), 'Heartbeat')
    same_seq = []
    for rid, body, status, code, update in state['heartbeat_same_seq']:
        assert heartbeat.is_valid(body)
        same_seq.append([rid, body['seq'], canonical_bytes(body), status, code, update])
    _heartbeat_cases(same_seq, rules)
    recovery = rules['on_sequence_conflict']
    for status, code, steps in state['heartbeat_recovery']:
        assert (recovery['steps'] if {'status': status, 'code': code} == recovery['trigger'] else []) == steps
    for current, event, expected in _read(path, 'vectors/transition.json'):
        assert http['session']['transition'][current].get(event) == expected
