"""Check the release file against the locally installed approval."""

from typing import TYPE_CHECKING

from qarness_protocol.errors import ErrorCode, ReleaseError
from qarness_protocol.release import ApprovedRelease, verify_manifest

if TYPE_CHECKING:
    from pathlib import Path

    from qarness_protocol.channel import Channel


def verify_approved_release(manifest_path: Path, expected_sha256: str | None, channel: Channel) -> ApprovedRelease:
    try:
        manifest = manifest_path.read_bytes()
    except FileNotFoundError:
        raise ReleaseError(ErrorCode.MANIFEST_NOT_APPROVED, 'release manifest is missing') from None
    except OSError:
        raise ReleaseError(ErrorCode.MALFORMED, 'could not read release manifest') from None
    return verify_manifest(manifest, expected_sha256, channel)
