"""Detached Ed25519 release signature parsing and verification."""

from dataclasses import dataclass
from typing import cast

from cryptography.exceptions import InvalidSignature

from ._encoding import decode_base64url, parse_key_id
from .anchors import CHANNELS, Channel, TrustAnchors, check_key_channel
from .canonical import canonical_bytes, hash_canonical_bytes, parse_json
from .errors import ErrorCode, ReleaseError


@dataclass(frozen=True, slots=True)
class DetachedSignature:
    key_id: str
    signature: bytes

    def __post_init__(self) -> None:
        parse_key_id(self.key_id)
        if len(self.signature) != 64:
            raise ReleaseError(ErrorCode.MALFORMED, "Ed25519 signature must be 64 bytes")


@dataclass(frozen=True, slots=True)
class VerifiedRelease:
    manifest_sha256: str
    key_id: str
    canonical_bytes: bytes


def parse_signature(data: bytes) -> DetachedSignature:
    """Parse the exact release.sig envelope and decode the signature bytes."""
    obj = parse_json(data)
    if not isinstance(obj, dict) or obj.keys() != {"key_id", "signature"}:
        raise ReleaseError(ErrorCode.MALFORMED, "signature must contain key_id and signature")
    fields = cast("dict[str, object]", obj)
    return DetachedSignature(
        parse_key_id(fields["key_id"]), decode_base64url(fields["signature"], size=64)
    )


def verify(
    manifest_bytes_or_obj: object, sig: DetachedSignature, anchors: TrustAnchors, channel: Channel
) -> VerifiedRelease:
    """Authenticate a release's canonical bytes against channel-specific anchors."""
    raw = manifest_bytes_or_obj if isinstance(manifest_bytes_or_obj, bytes) else None
    obj = parse_json(raw) if raw is not None else manifest_bytes_or_obj
    if isinstance(obj, dict):
        obj = cast("dict[str, object]", obj).copy()
    canonical = canonical_bytes(obj)
    if raw is not None and raw != canonical:
        raise ReleaseError(ErrorCode.NON_CANONICAL, "release manifest must be RFC 8785 JSON")
    data = canonical if raw is None else raw
    if channel not in CHANNELS:
        raise ReleaseError(ErrorCode.MALFORMED, "invalid verification channel")
    check_key_channel(sig.key_id, channel)
    key = anchors.keys.get(sig.key_id) if anchors.channel == channel else None
    if key is None:
        raise ReleaseError(ErrorCode.ISSUER_UNKNOWN, "issuer is absent from channel trust anchors")
    try:
        key.verify(sig.signature, data)
    except InvalidSignature:
        raise ReleaseError(ErrorCode.SIGNATURE_INVALID, "release signature is invalid") from None

    # Content checks run only after the bytes are authenticated.
    if not isinstance(obj, dict):
        raise ReleaseError(ErrorCode.MALFORMED, "release manifest must be a JSON object")
    fields = cast("dict[str, object]", obj)
    if "channel" not in fields:
        raise ReleaseError(ErrorCode.MALFORMED, "release manifest must declare its channel")
    if fields["channel"] != channel:
        raise ReleaseError(ErrorCode.CHANNEL_MISMATCH, "manifest channel differs from verifier")
    return VerifiedRelease(hash_canonical_bytes(data), sig.key_id, data)
