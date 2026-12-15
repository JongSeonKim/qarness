import pytest

from deploy.daemon import images
from deploy.daemon.images import (
    RELEASE_IMAGE_PATTERN,
    ImageRefs,
    parse_index,
    validate_digests,
    validate_inspect,
)

pytestmark = pytest.mark.unit


_INDEX = 'application/vnd.oci.image.index.v1+json'
_MANIFEST = 'application/vnd.oci.image.manifest.v1+json'
_DOCKER_LIST = 'application/vnd.docker.distribution.manifest.list.v2+json'
_DOCKER_MANIFEST = 'application/vnd.docker.distribution.manifest.v2+json'
_REPOSITORY = 'ghcr.io/jongseonkim/qarness-runner/test/daemon'


def _digest(number: int) -> str:
    return f'sha256:{number:064x}'


@pytest.fixture
def manifests() -> list[dict[str, object]]:
    """Provide both platform descriptors and an attestation."""
    return [
        {
            'mediaType': _MANIFEST,
            'platform': {'os': 'linux', 'architecture': 'arm64', 'variant': 'v8'},
            'digest': _digest(1),
        },
        {
            'mediaType': _MANIFEST,
            'platform': {'os': 'unknown', 'architecture': 'unknown'},
            'annotations': {'vnd.docker.reference.type': 'attestation-manifest'},
            'digest': _digest(2),
        },
        {
            'mediaType': _MANIFEST,
            'platform': {'os': 'linux', 'architecture': 'amd64'},
            'digest': _digest(3),
        },
    ]


def _index(manifests: list[dict[str, object]]) -> dict[str, object]:
    return {'schemaVersion': 2, 'mediaType': _INDEX, 'manifests': manifests}


def test_parse_index_ignores_attestation(manifests: list[dict[str, object]]) -> None:
    """Select role images without treating attestations as platform images."""
    assert parse_index(_index(manifests), _REPOSITORY) == {
        'linux/arm64': f'{_REPOSITORY}@{_digest(1)}',
        'linux/amd64': f'{_REPOSITORY}@{_digest(3)}',
    }


def test_parse_docker_manifest_list(manifests: list[dict[str, object]]) -> None:
    """Accept a Docker manifest list as an alternative to an OCI index."""
    for manifest in manifests:
        manifest['mediaType'] = _DOCKER_MANIFEST
    index = {**_index(manifests), 'mediaType': _DOCKER_LIST}
    assert parse_index(index, _REPOSITORY) == {
        'linux/arm64': f'{_REPOSITORY}@{_digest(1)}',
        'linux/amd64': f'{_REPOSITORY}@{_digest(3)}',
    }


def test_parse_index_rejects_missing_and_duplicate_platforms(
    manifests: list[dict[str, object]],
) -> None:
    """Require each supported platform exactly once."""
    with pytest.raises(ValueError, match='missing platforms: linux/amd64'):
        parse_index(_index(manifests[:2]), _REPOSITORY)
    with pytest.raises(ValueError, match='duplicate platform linux/arm64'):
        parse_index(_index([*manifests, manifests[0]]), _REPOSITORY)


def test_parse_index_rejects_nested_index_and_invalid_digest(
    manifests: list[dict[str, object]],
) -> None:
    """Require platform descriptors to pin image manifests."""
    original = manifests[0]
    for substitute, message in (
        ({'mediaType': _INDEX}, 'must reference an image manifest'),
        ({'mediaType': _DOCKER_LIST}, 'must reference an image manifest'),
        ({'digest': 'sha256:123'}, 'must include a SHA-256 digest'),
    ):
        manifests[0] = {**original, **substitute}
        with pytest.raises(ValueError, match=message):
            parse_index(_index(manifests), _REPOSITORY)


@pytest.mark.parametrize('channel', ['test', 'production'])
@pytest.mark.parametrize('role', ['daemon', 'tc', 'review'])
def test_release_reference_pattern(channel: str, role: str) -> None:
    """Match digest-pinned product references for each role and channel."""
    ref = f'ghcr.io/jongseonkim/qarness-runner/{channel}/{role}@sha256:{"a" * 64}'
    assert RELEASE_IMAGE_PATTERN.fullmatch(ref)
    for invalid in (
        ref.replace('ghcr.io', 'localhost'),
        ref.replace('jongseonkim/', ''),
        ref.replace(f'/{channel}/', '/staging/'),
        ref.replace(f'/{role}@', '/worker@'),
        ref.replace('@sha256', ':latest@sha256'),
        ref.replace('a' * 64, 'A' * 64),
        ref[:-1],
    ):
        assert RELEASE_IMAGE_PATTERN.fullmatch(invalid) is None


def test_digests_emits_pushed_and_release_refs(
    monkeypatch: pytest.MonkeyPatch,
    manifests: list[dict[str, object]],
) -> None:
    """Keep registry and release references on the same platform digest."""
    inspected: list[str] = []

    def inspect(ref: str) -> dict[str, object]:
        inspected.append(ref)
        return _index(manifests)

    monkeypatch.setattr(images, '_raw_manifest', inspect)
    data = images.digests('ghcr.io', 'test', 'v0.1.0-abc')
    assert inspected == [
        f'ghcr.io/jongseonkim/qarness-runner/test/{role}:v0.1.0-abc' for role in ('daemon', 'tc', 'review')
    ]
    assert data['linux/arm64']['daemon'] == _refs('daemon', 1)
    assert data['linux/amd64']['review'] == _refs('review', 3)


def _refs(role: str, number: int) -> ImageRefs:
    path = f'jongseonkim/qarness-runner/test/{role}@{_digest(number)}'
    return {'pushed': f'ghcr.io/{path}', 'release': f'ghcr.io/{path}'}


@pytest.fixture
def digest_pairs() -> dict[str, dict[str, ImageRefs]]:
    """Provide distinct release images for all role and platform pairs."""
    return {
        platform: {role: _refs(role, index * 3 + offset) for offset, role in enumerate(('daemon', 'tc', 'review'))}
        for index, platform in enumerate(('linux/arm64', 'linux/amd64'))
    }


def test_validate_digests_flags_reuse_across_platforms_and_repositories(
    digest_pairs: dict[str, dict[str, ImageRefs]],
) -> None:
    """Reject reuse of an image digest across roles or platforms."""
    refs, errors = validate_digests(digest_pairs)
    assert len(refs) == 6
    assert refs['linux/arm64', 'daemon'] == _refs('daemon', 0)['pushed']
    assert errors == []

    digest_pairs['linux/amd64']['review'] = _refs('review', 0)
    _, errors = validate_digests(digest_pairs)
    assert errors == [f'linux/amd64/review: digest {_digest(0)} is also used by linux/arm64/daemon']


def test_validate_digests_rejects_mismatched_release_digest(
    digest_pairs: dict[str, dict[str, ImageRefs]],
) -> None:
    """Reject a release reference that changes the pushed digest."""
    digest_pairs['linux/amd64']['review']['release'] = _refs('review', 0)['release']
    _, errors = validate_digests(digest_pairs)
    assert errors == ['linux/amd64/review: pushed and release references must be identical']


def test_validate_inspect_checks_role_label() -> None:
    """Reject a pulled image whose role label is incorrect."""
    labels = {
        'org.qarness.role': 'review',
        'org.qarness.protocol': '1.0.0',
        'org.qarness.worker_protocol': '1.0.0',
        'org.opencontainers.image.source': 'https://github.com/JongSeonKim/qarness-web',
        'org.opencontainers.image.revision': 'a' * 40,
        'org.opencontainers.image.version': '0.1.0',
    }
    config = {'User': '10001:10001', 'Volumes': None, 'Labels': labels}
    info = {'Os': 'linux', 'Architecture': 'arm64', 'Config': config}
    assert validate_inspect(info, 'linux/arm64', 'review', '0.1.0') == []
    assert validate_inspect(info, 'linux/arm64', 'tc', '0.1.0') == ["org.qarness.role is 'review', expected 'tc'"]
