"""Validate canonical release metadata against an independently approved digest."""

import json
import re

from dataclasses import dataclass
from importlib.resources import files
from typing import cast

from .canonical import canonical_bytes, hash_canonical_bytes, parse_json
from .channel import CHANNELS, Channel
from .errors import ErrorCode, ReleaseError
from .images import release_images
from .schema import validator

SHA256_HEX = re.compile(r'[0-9a-f]{64}')

_contract = json.loads(files('qarness_protocol').joinpath('release-contract.json').read_bytes())
PROTOCOL_VERSION: str = _contract['protocol']
CONTRACT_SHA256: str = _contract['contract_sha256']
_release_schema = validator(_contract['schema'], 'Release')


@dataclass(frozen=True, slots=True)
class ApprovedRelease:
    manifest_sha256: str
    fields: dict[str, object]
    images: dict[str, str]


def verify_manifest(data: bytes, expected_sha256: str | None, channel: Channel) -> ApprovedRelease:
    """Verify the independent pin before using any release data."""
    if expected_sha256 is None or not SHA256_HEX.fullmatch(expected_sha256):
        raise ReleaseError(ErrorCode.TRUST_CONFIG_INVALID, 'an independent manifest SHA-256 is required')
    digest = hash_canonical_bytes(data)
    if digest != expected_sha256:
        raise ReleaseError(ErrorCode.MANIFEST_NOT_APPROVED, 'manifest hash differs from the approved hash')
    obj = parse_json(data)
    if canonical_bytes(obj) != data:
        raise ReleaseError(ErrorCode.NON_CANONICAL, 'release manifest must be RFC 8785 JSON')
    if not isinstance(obj, dict):
        raise ReleaseError(ErrorCode.MALFORMED, 'release manifest must be a JSON object')
    fields = cast('dict[str, object]', obj)
    if channel not in CHANNELS or fields.get('channel') != channel:
        raise ReleaseError(ErrorCode.CHANNEL_MISMATCH, 'manifest channel differs from installation')
    images = release_images(fields.get('images'), channel)
    if not _release_schema.is_valid(fields):
        raise ReleaseError(ErrorCode.MALFORMED, 'manifest does not match the adopted Release schema')
    if fields['contract_sha256'] != CONTRACT_SHA256:
        raise ReleaseError(ErrorCode.MALFORMED, 'manifest contract SHA-256 differs from the adopted contract')
    return ApprovedRelease(digest, fields, images)
