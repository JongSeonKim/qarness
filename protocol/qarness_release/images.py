"""Parsing for digest-pinned OCI image references."""

import re
from dataclasses import dataclass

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
