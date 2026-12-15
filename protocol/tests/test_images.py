import pytest

from qarness_protocol.errors import ErrorCode, ReleaseError
from qarness_protocol.images import PinnedImage, parse_pinned_image

pytestmark = pytest.mark.unit


_DIGEST = 'sha256:' + 'ab' * 32


def test_parse_pinned_image() -> None:
    """Split a digest-pinned image reference into repository and digest."""
    assert parse_pinned_image(f'ghcr.io/qarness/review.worker@{_DIGEST}') == PinnedImage(
        registry='ghcr.io', repository='qarness/review.worker', digest=_DIGEST
    )


@pytest.mark.parametrize(
    'ref',
    [
        'ghcr.io/qarness/review:latest',
        f'ghcr.io/qarness/review:latest@{_DIGEST}',
        'ghcr.io/qarness/review@sha256:' + 'AB' * 32,
        f'ghcr.io/qarness/review@{_DIGEST[:-1]}',
        f'review@{_DIGEST}',
    ],
)
def test_reject_invalid_image_references(ref: str) -> None:
    """Reject image references that lack a valid pinned digest."""
    with pytest.raises(ReleaseError) as caught:
        parse_pinned_image(ref)
    assert caught.value.code == ErrorCode.MALFORMED
