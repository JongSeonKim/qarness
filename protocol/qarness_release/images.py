"""Parsing for digest-pinned OCI image references."""

import re
from dataclasses import dataclass
from typing import cast

from .anchors import Channel
from .errors import ErrorCode, ReleaseError

_PINNED_IMAGE = re.compile(
    r"(?P<registry>[a-z0-9.-]+)/(?P<repository>[a-z0-9._/-]+)@(?P<digest>sha256:[0-9a-f]{64})"
)


@dataclass(frozen=True, slots=True)
class PinnedImage:
    registry: str
    repository: str
    digest: str


def parse_pinned_image(ref: str) -> PinnedImage:
    """Split an image reference into registry, repository, and algorithm-prefixed digest."""
    match = _PINNED_IMAGE.fullmatch(ref)
    if match is None:
        raise ReleaseError(ErrorCode.MALFORMED, "image reference must include a SHA-256 digest")
    registry, repository, digest = match.groups()
    return PinnedImage(registry, repository, digest)


RELEASE_IMAGE_PATTERN = re.compile(
    r"ghcr\.io/jongseonkim/qarness-runner/(test|production)/(daemon|tc|review)@"
    r"(sha256:[0-9a-f]{64})"
)
RELEASE_ROLES = ("daemon", "tc", "review")


def release_images(value: object, channel: Channel) -> dict[str, str]:
    """Validate each E05 Image reference against its signed channel and role."""
    if not isinstance(value, dict) or value.keys() != set(RELEASE_ROLES):
        raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, "expected daemon, tc and review images")
    images: dict[str, str] = {}
    digests: set[str] = set()
    for role in RELEASE_ROLES:
        ref = cast("dict[str, object]", value)[role]
        match = RELEASE_IMAGE_PATTERN.fullmatch(ref) if isinstance(ref, str) else None
        if match is None or match.group(2) != role:
            raise ReleaseError(ErrorCode.IMAGE_REF_INVALID, f"invalid release image for {role}")
        if match.group(1) != channel:
            raise ReleaseError(
                ErrorCode.IMAGE_REF_INVALID, f"{role} image is in a different channel"
            )
        digest = match.group(3)
        if digest in digests:
            raise ReleaseError(
                ErrorCode.IMAGE_REF_INVALID, "release image digests must be distinct"
            )
        digests.add(digest)
        images[role] = match.group()
    return images
