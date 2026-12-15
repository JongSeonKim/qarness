"""Check the installer-approved release against one external Ed25519 anchor."""

from dataclasses import dataclass
from pathlib import Path

from qarness_release.anchors import (
    Channel,
    TrustAnchors,
    check_key_channel,
    parse_anchor_entries,
    spki_sha256,
)
from qarness_release.errors import ErrorCode, ReleaseError
from qarness_release.signature import VerifiedRelease, parse_signature, verify

# E05 x-release.production_trust, vault fe40046, Ed25519 release test key.
_TEST_RELEASE_SPKI = "cb5b7bf32fa594128a060a6ebd9f4f9bc9e2dda6d6a169b8d0bc77aeebe0b79f"


@dataclass(frozen=True, slots=True)
class ReleaseApproval:
    anchors_path: Path
    channel: Channel
    key_id: str
    spki_sha256: str
    manifest_sha256: str


def _load_single_anchor(approval: ReleaseApproval) -> TrustAnchors:
    try:
        keys = parse_anchor_entries(approval.anchors_path.read_bytes())
    except OSError:
        raise ReleaseError(
            ErrorCode.TRUST_CONFIG_INVALID, "could not read the anchor file"
        ) from None
    except ReleaseError as error:
        raise ReleaseError(ErrorCode.TRUST_CONFIG_INVALID, str(error)) from None
    if len(keys) != 1:
        raise ReleaseError(ErrorCode.TRUST_CONFIG_INVALID, "expected exactly one Ed25519 anchor")

    key_id, entry = next(iter(keys.items()))
    check_key_channel(key_id, approval.channel)
    fingerprint = spki_sha256(entry.public_key)
    if approval.channel == "production" and fingerprint == _TEST_RELEASE_SPKI:
        raise ReleaseError(ErrorCode.TEST_KEY_IN_PRODUCTION, "production forbids test keys")
    if not fingerprint == entry.fingerprint == approval.spki_sha256:
        raise ReleaseError(ErrorCode.TRUST_PIN_MISMATCH, "anchor fingerprint differs from approval")
    if key_id != approval.key_id:
        raise ReleaseError(ErrorCode.TRUST_PIN_MISMATCH, "anchor key ID differs from approval")
    return TrustAnchors(approval.channel, {key_id: entry.public_key})


def verify_approved_release(
    approval: ReleaseApproval, manifest_path: Path, signature_path: Path
) -> VerifiedRelease:
    anchors = _load_single_anchor(approval)
    try:
        sig = parse_signature(signature_path.read_bytes())
        if sig.key_id != approval.key_id:
            raise ReleaseError(
                ErrorCode.TRUST_PIN_MISMATCH, "signature key ID differs from approval"
            )
        manifest = manifest_path.read_bytes()
    except OSError:
        raise ReleaseError(ErrorCode.MALFORMED, "could not read release files") from None

    release = verify(manifest, sig, anchors, approval.channel)
    if release.manifest_sha256 != approval.manifest_sha256:
        raise ReleaseError(ErrorCode.MANIFEST_NOT_APPROVED, "manifest hash differs from approval")
    return release
