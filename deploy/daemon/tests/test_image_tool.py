import pytest

from tools.images import parse_index, validate_digests, validate_inspect

_INDEX = "application/vnd.oci.image.index.v1+json"
_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
_REPOSITORY = "localhost/qarness-runner/test/daemon"


def _digest(number: int) -> str:
    return f"sha256:{number:064x}"


@pytest.fixture
def manifests() -> list[dict[str, object]]:
    return [
        {
            "mediaType": _MANIFEST,
            "platform": {"os": "linux", "architecture": "arm64", "variant": "v8"},
            "digest": _digest(1),
        },
        {
            "mediaType": _MANIFEST,
            "platform": {"os": "unknown", "architecture": "unknown"},
            "annotations": {"vnd.docker.reference.type": "attestation-manifest"},
            "digest": _digest(2),
        },
        {
            "mediaType": _MANIFEST,
            "platform": {"os": "linux", "architecture": "amd64"},
            "digest": _digest(3),
        },
    ]


def _index(manifests: list[dict[str, object]]) -> dict[str, object]:
    return {"schemaVersion": 2, "mediaType": _INDEX, "manifests": manifests}


def test_parse_index_ignores_attestation(manifests: list[dict[str, object]]) -> None:
    assert parse_index(_index(manifests), _REPOSITORY) == {
        "linux/arm64": f"{_REPOSITORY}@{_digest(1)}",
        "linux/amd64": f"{_REPOSITORY}@{_digest(3)}",
    }


def test_parse_index_rejects_missing_and_duplicate_platforms(
    manifests: list[dict[str, object]],
) -> None:
    with pytest.raises(ValueError, match="missing platforms: linux/amd64"):
        parse_index(_index(manifests[:2]), _REPOSITORY)
    with pytest.raises(ValueError, match="duplicate platform linux/arm64"):
        parse_index(_index([*manifests, manifests[0]]), _REPOSITORY)


def test_parse_index_rejects_nested_index_and_invalid_digest(
    manifests: list[dict[str, object]],
) -> None:
    original = manifests[0]
    for substitute, message in (
        ({"mediaType": _INDEX}, "must reference an image manifest"),
        ({"digest": "sha256:123"}, "must include a SHA-256 digest"),
    ):
        manifests[0] = {**original, **substitute}
        with pytest.raises(ValueError, match=message):
            parse_index(_index(manifests), _REPOSITORY)


def test_validate_digests_flags_reuse_across_platforms_and_repositories() -> None:
    data = {
        platform: {
            role: f"localhost/qarness-runner/test/{role}@{_digest(index * 3 + offset)}"
            for offset, role in enumerate(("daemon", "tc", "review"))
        }
        for index, platform in enumerate(("linux/arm64", "linux/amd64"))
    }
    refs, errors = validate_digests(data)
    assert len(refs) == 6
    assert errors == []

    data["linux/amd64"]["review"] = f"localhost/qarness-runner/test/review@{_digest(0)}"
    _, errors = validate_digests(data)
    assert errors == [f"linux/amd64/review: digest {_digest(0)} is also used by linux/arm64/daemon"]


def test_validate_inspect_checks_role_label() -> None:
    labels = {
        "org.qarness.role": "review",
        "org.qarness.protocol": "1.0.0",
        "org.qarness.worker_protocol": "1.0.0",
        "org.opencontainers.image.source": "https://github.com/JongSeonKim/qarness-runner",
        "org.opencontainers.image.revision": "a" * 40,
        "org.opencontainers.image.version": "0.1.0",
    }
    config = {"User": "10001:10001", "Volumes": None, "Labels": labels}
    info = {"Os": "linux", "Architecture": "arm64", "Config": config}
    assert validate_inspect(info, "linux/arm64", "review", "0.1.0") == []
    assert validate_inspect(info, "linux/arm64", "tc", "0.1.0") == [
        "org.qarness.role is 'review', expected 'tc'"
    ]
