"""Parsing for digest-pinned OCI image references."""

import re

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from .errors import ErrorCode, ReleaseError

if TYPE_CHECKING:
    from .channel import Channel

_PINNED_IMAGE = re.compile(r'(?P<registry>[a-z0-9.-]+)/(?P<repository>[a-z0-9._/-]+)@(?P<digest>sha256:[0-9a-f]{64})')


@dataclass(frozen=True, slots=True)
class PinnedImage:
    registry: str
    repository: str
    digest: str


def parse_pinned_image(ref: str) -> PinnedImage:
    """Split an image reference into registry, repository, and algorithm-prefixed digest."""
    match = _PINNED_IMAGE.fullmatch(ref)
    if match is None:
        raise ReleaseError(ErrorCode.MALFORMED, 'image reference must include a SHA-256 digest')
    registry, repository, digest = match.groups()
    return PinnedImage(registry, repository, digest)


RELEASE_IMAGE_PATTERN = re.compile(
    r'ghcr\.io/jongseonkim/qarness/(test|production)/(daemon|tc|review)@'
    r'(sha256:[0-9a-f]{64})'
)
RELEASE_ROLES = ('daemon', 'tc', 'review')


def _release_image(ref: object, role: str, channel: Channel) -> re.Match[str]:
    match = RELEASE_IMAGE_PATTERN.fullmatch(ref) if isinstance(ref, str) else None
    if match is None or match.group(2) != role:
        raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, f'invalid release image for {role}')
    if match.group(1) != channel:
        raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, f'{role} image is in a different channel')
    return match


def release_images(value: object, channel: Channel) -> dict[str, str]:
    """Validate each E05 Image reference against the approved channel and role."""
    if not isinstance(value, dict) or value.keys() != set(RELEASE_ROLES):
        raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, 'expected daemon, tc and review images')
    images: dict[str, str] = {}
    digests: set[str] = set()
    for role in RELEASE_ROLES:
        match = _release_image(cast('dict[str, object]', value)[role], role, channel)
        digest = match.group(3)
        if digest in digests:
            raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, 'release image digests must be distinct')
        digests.add(digest)
        images[role] = match.group()
    return images


def verify_image_evidence(
    ref: str, manifest: bytes, config: bytes | None, platform: str, role: str, *, channel: Channel
) -> None:
    """Verify original OCI bytes for a pinned role image in the approved channel."""
    from .canonical import hash_canonical_bytes, parse_json

    def fields(data: object) -> dict[str, object]:
        if not isinstance(data, dict):
            raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, 'expected an OCI object')
        return cast('dict[str, object]', data)

    digest = _release_image(ref, role, channel).group(3)
    if digest != 'sha256:' + hash_canonical_bytes(manifest):
        raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, 'OCI manifest digest differs from reference')
    document = fields(parse_json(manifest))
    if (
        document.get('schemaVersion') != 2
        or document.get('mediaType')
        not in (
            'application/vnd.oci.image.manifest.v1+json',
            'application/vnd.docker.distribution.manifest.v2+json',
        )
        or 'manifests' in document
        or not isinstance(document.get('layers'), list)
    ):
        raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, 'expected a single platform image manifest')
    descriptor = fields(document.get('config'))
    if (
        config is None
        or descriptor.get('size') != len(config)
        or descriptor.get('digest') != 'sha256:' + hash_canonical_bytes(config)
    ):
        raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, 'OCI config evidence differs from descriptor')
    info = fields(parse_json(config))
    labels = fields(fields(info.get('config')).get('Labels'))
    if f'{info.get("os")}/{info.get("architecture")}' != platform or labels.get('org.qarness.role') != role:
        raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, 'OCI platform or role differs from release')
