"""Build text and PNG fixtures for secret scanning tests."""

import struct
import zlib

from itertools import starmap
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence


def joined(parts: Sequence[str | dict[str, Any]]) -> str:
    """Join literal pieces and repeated runs into their text."""
    return ''.join(part if isinstance(part, str) else part['s'] * part['n'] for part in parts)


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def _meta_chunk(kind: str, keyword: str | None, parts: Sequence[str | dict[str, Any]]) -> bytes:
    text, name = joined(parts), (keyword or '').encode()
    if kind == 'tEXt':
        return _chunk(b'tEXt', name + b'\0' + text.encode('latin-1'))
    if kind == 'zTXt':
        return _chunk(b'zTXt', name + b'\0\0' + zlib.compress(text.encode('latin-1')))
    if kind == 'iTXt':
        return _chunk(b'iTXt', name + b'\0\0\0\0\0' + text.encode())
    if kind == 'iTXtz':
        return _chunk(b'iTXt', name + b'\0\1\0\0\0' + zlib.compress(text.encode()))
    return _chunk(b'eXIf', text.encode('latin-1'))


def sample_png(meta: Sequence[Sequence[Any]] = (), damage: str | None = None) -> bytes:
    """Build a minimal PNG with metadata chunks and optional damage."""
    head = _chunk(b'IHDR', struct.pack('>IIBBBBB', damage != 'zero_width', 1, 8, 0, 0, 0, 0))
    extra = b''.join(starmap(_meta_chunk, meta))
    if damage == 'bad_ztxt':
        extra += _chunk(b'zTXt', b'Comment\0\0broken')
    body = [
        head,
        extra,
        b'' if damage == 'no_idat' else _chunk(b'IDAT', zlib.compress(b'\0\0')),
        b'' if damage == 'no_iend' else _chunk(b'IEND', b''),
    ]
    if damage == 'ihdr_not_first':
        body = [body[2], body[0], body[3]]
    raw = bytes.fromhex('89504e470d0a1a0a') + b''.join(body)
    if damage == 'bad_crc':
        raw = raw[:29] + bytes([raw[29] ^ 1]) + raw[30:]
    if damage == 'cut_tail':
        return raw[:-5]
    return raw + b'x' if damage == 'tail' else raw


def file_content(spec: Any) -> bytes:
    """Build the bytes a contract table row describes."""
    if isinstance(spec, list):
        return joined(spec).encode()
    if 'hex' in spec:
        return bytes.fromhex(spec['hex'])
    return sample_png(**spec['png'])
