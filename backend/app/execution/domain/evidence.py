"""Detect secrets in agent text and evidence files, mask them, and judge what a file may become."""

import re
import struct
import zlib

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

if TYPE_CHECKING:
    from collections.abc import Mapping

type FileForm = Literal['png', 'txt']
type FileState = Literal['registered', 'missing', 'quarantined']

MASK = '[가림]'
MEDIA_TYPES: Mapping[FileForm, str] = {'png': 'image/png', 'txt': 'text/plain'}
CONTENT_TYPES: Mapping[FileForm, str] = {'png': 'image/png', 'txt': 'text/plain; charset=utf-8'}
QUARANTINED: tuple[str, ...] = (
    'private_key',
    'auth_header',
    'cookie',
    'url_password',
    'known_token',
    'jwt',
    'named_secret',
    'unchecked',
)
UPLOAD_ANSWERS: Mapping[FileState, str] = {
    'registered': 'complete',
    'quarantined': 'complete',
    'missing': 'failed',
}

_EXEMPT = (
    r'\*{3,}|\[가림\]|\[REDACTED\]|<[^<>\s]{1,40}>|'
    r'[$#]?\{\{?[^{}\s]{1,40}\}\}?|[0-9]{1,4}[-~][0-9]{1,4}(?![0-9A-Za-z])'
)
_RULES: tuple[tuple[str, str], ...] = (
    (
        'private_key',
        (
            r'(?P<value>-----BEGIN (?:[A-Z0-9]+ ){0,3}PRIVATE KEY(?: BLOCK)?-----'
            r'(?:[\s\S]*?-----END (?:[A-Z0-9]+ ){0,3}PRIVATE KEY(?: BLOCK)?-----|[\s\S]*))'
        ),
    ),
    (
        'auth_header',
        (
            r"""(?i:(?<![A-Za-z0-9])authorization\\?["']?\s*[:=]\s*\\?["']?(?:bearer|basic))"""
            r"""\s+(?P<value>[A-Za-z0-9._~+/=-]{8,})"""
        ),
    ),
    (
        'auth_header',
        (
            r'(?i:(?<![A-Za-z0-9])bearer)\s+(?=[A-Za-z._~+/=-]*[0-9])'
            r'(?P<value>[A-Za-z0-9._~+/=-]{20,})'
        ),
    ),
    (
        'cookie',
        (
            r"""(?i:(?<![A-Za-z0-9_-])set-cookie)\\?["']?\s*[:=]\s*[\[\\"']{0,3}"""
            r"""[A-Za-z0-9_.-]+=(?!@EXEMPT@)(?P<value>[^;,\s"'\\]+)"""
        ),
    ),
    (
        'cookie',
        (
            r"""(?i:(?<![A-Za-z0-9_-])cookie)\\?["']?\s*[:=]\s*[\[\\"']{0,3}"""
            r"""(?:[A-Za-z0-9_.-]+=(?:@EXEMPT@)?;\s*){0,50}[A-Za-z0-9_.-]+=(?!@EXEMPT@)"""
            r"""(?P<value>[^;\s"'\\][^\r\n"'\\]*)"""
        ),
    ),
    (
        'url_password',
        r"""(?i:(?<![a-z0-9+.-])[a-z][a-z0-9+.-]{1,20})://[^\s/?#:@"'<>]*:(?!@EXEMPT@)(?P<value>[^\s/?#@"'<>]+)@""",
    ),
    ('known_token', r"""(?<![A-Za-z0-9])(?P<value>(?:AKIA|ASIA)[0-9A-Z]{16})(?![0-9A-Za-z])"""),
    ('known_token', r"""(?<![A-Za-z0-9])(?P<value>gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})"""),
    ('known_token', r"""(?<![A-Za-z0-9])(?P<value>xox[abeoprs]-[A-Za-z0-9-]{10,})"""),
    (
        'known_token',
        r"""(?<![A-Za-z0-9_-])(?P<value>sk-(?=[A-Za-z_-]*[0-9])(?=[a-z0-9_-]*[A-Z])[A-Za-z0-9_-]{20,})""",
    ),
    ('known_token', r"""(?<![A-Za-z0-9])(?P<value>qwa_[A-HJ-NP-Za-km-z2-9_-]{44})"""),
    ('jwt', r"""(?<![A-Za-z0-9_-])(?P<value>eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{8,})"""),
    (
        'named_secret',
        (
            r"""(?i:(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{0,40}(?:password|passwd|passphrase|pwd)|비밀번호|암호)"""
            r"""\\?[*"'`]{0,3}\s*[:=]\s*\\?["'`]?(?!@EXEMPT@|/)"""
            r"""(?=[!#$%*+./0-9:=?@A-Z^_a-z|~-]{0,200}[0-9!#$%*+@^~])"""
            r"""(?P<value>[!#$%*+./0-9:=?@A-Z^_a-z|~-]{4,})"""
        ),
    ),
    (
        'named_secret',
        (
            r"""(?i:(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{0,40}(?:secret|secret[_-]?key|token|api[ _-]?key|"""
            r"""access[_-]?key|private[_-]?key)|토큰|API 키|시크릿)"""
            r"""\\?[*"'`]{0,3}\s*[:=]\s*\\?["'`]?(?!@EXEMPT@|/)"""
            r"""(?=[!#$%*+./0-9:=?@A-Z^_a-z|~-]{0,200}[0-9])"""
            r"""(?=[!#$%*+./0-9:=?@A-Z^_a-z|~-]{0,200}[A-Za-z])"""
            r"""(?P<value>[!#$%*+./0-9:=?@A-Z^_a-z|~-]{8,})"""
        ),
    ),
)
_COMPILED_RULES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(pattern.replace('@EXEMPT@', '(?:' + _EXEMPT + ')'))) for kind, pattern in _RULES
)
_KINDS: tuple[str, ...] = tuple(dict.fromkeys(kind for kind, _ in _RULES))

_PNG_SIGNATURE = bytes.fromhex('89504e470d0a1a0a')
_PNG_NOT_SCANNED = frozenset({'IHDR', 'PLTE', 'IDAT', 'IEND'})
_PNG_TEXT_CHUNKS: Mapping[str, str] = {'tEXt': 'latin-1', 'zTXt': 'latin-1', 'iTXt': 'utf-8'}
_INFLATED_MAX_BYTES = 1048576
_PC_REASON = re.compile(r'^[a-z][a-z0-9_]{0,63}$')


@dataclass(frozen=True, slots=True)
class FileVerdict:
    """What became of one file: its state and, if it does not pass, why."""

    state: FileState
    reason: str | None


class _DamagedError(Exception):
    """A file that is not in the agreed form."""


class _UncheckedError(Exception):
    """A compressed text that would inflate past the limit."""


def _matches(text: str) -> list[tuple[str, int, int]]:
    return [(kind, *match.span('value')) for kind, pattern in _COMPILED_RULES for match in pattern.finditer(text)]


def secret_kind(text: str) -> str | None:
    """The first kind of secret in the text in rule order, or nothing."""
    found = {kind for kind, *_ in _matches(text)}
    return next((kind for kind in _KINDS if kind in found), None)


def mask_text(text: str) -> str:
    """Replace each secret value in the text with the mask, joining overlapping or touching spans."""
    spans: list[list[int]] = []
    for start, end in sorted((start, end) for _, start, end in _matches(text)):
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(end, spans[-1][1])
        else:
            spans.append([start, end])
    parts: list[str] = []
    position = 0
    for start, end in spans:
        parts.extend((text[position:start], MASK))
        position = end
    parts.append(text[position:])
    return ''.join(parts)


def mask_body(body: dict[str, object]) -> dict[str, object]:
    """Mask every string value in a stored result body, leaving keys as they are."""
    return cast('dict[str, object]', _mask_value(body))


type _Container = dict[str, object] | list[object]


def _mask_leaf(value: object) -> tuple[object, _Container | None]:
    if isinstance(value, str):
        return mask_text(value), None
    if isinstance(value, dict):
        return {}, cast('dict[str, object]', value)
    if isinstance(value, list):
        return [], cast('list[object]', value)
    return value, None


def _mask_value(value: object) -> object:
    root, original = _mask_leaf(value)
    if original is None:
        return root
    stack: list[tuple[_Container, _Container]] = [(original, cast('_Container', root))]
    while stack:
        source, target = stack.pop()
        if isinstance(source, dict):
            copied = cast('dict[str, object]', target)
            for key, item in source.items():
                masked, child = _mask_leaf(item)
                copied[key] = masked
                if child is not None:
                    stack.append((child, cast('_Container', masked)))
        elif isinstance(source, list):
            listed = cast('list[object]', target)
            for item in source:
                masked, child = _mask_leaf(item)
                listed.append(masked)
                if child is not None:
                    stack.append((child, cast('_Container', masked)))
    return root


def _inflate(data: bytes) -> bytes | None:
    unzip = zlib.decompressobj()
    try:
        out = unzip.decompress(data, _INFLATED_MAX_BYTES + 1)
    except zlib.error:
        raise _DamagedError from None
    if len(out) > _INFLATED_MAX_BYTES:
        return None
    if not unzip.eof:
        raise _DamagedError
    return out


def _png_chunk(raw: bytes, pos: int, seen: list[bytes]) -> tuple[bytes, bytes, int]:
    if (seen and seen[-1] == b'IEND') or len(raw) - pos < 12:
        raise _DamagedError
    size, kind = struct.unpack('>I4s', raw[pos : pos + 8])
    data, crc = raw[pos + 8 : pos + 8 + size], raw[pos + 8 + size : pos + 12 + size]
    if len(data) != size or len(crc) != 4 or struct.unpack('>I', crc)[0] != zlib.crc32(kind + data):
        raise _DamagedError
    if not seen and (kind != b'IHDR' or size != 13 or 0 in struct.unpack('>II', data[:8])):
        raise _DamagedError
    if kind == b'IEND' and size:
        raise _DamagedError
    return kind, data, pos + 12 + size


def _png_text(name: str, data: bytes) -> str | None:
    keyword, zero, rest = data.partition(b'\0')
    if not zero:
        raise _DamagedError
    if name == 'zTXt':
        if rest[:1] != b'\0':
            raise _DamagedError
        rest = _inflate(rest[1:])
    elif name == 'iTXt':
        head = rest[2:].split(b'\0', 2)
        if len(head) != 3 or rest[0] > 1 or rest[1] != 0:
            raise _DamagedError
        rest = _inflate(head[2]) if rest[0] else head[2]
    if rest is None:
        return None
    return keyword.decode('latin-1') + ': ' + rest.decode(_PNG_TEXT_CHUNKS[name], 'replace')


def _png_texts(raw: bytes) -> list[str]:
    pos, seen = 8, []
    texts: list[str | None] = []
    while pos < len(raw):
        kind, data, pos = _png_chunk(raw, pos, seen)
        seen.append(kind)
        name = kind.decode('latin-1')
        if name in _PNG_TEXT_CHUNKS:
            texts.append(_png_text(name, data))
        elif name not in _PNG_NOT_SCANNED:
            texts.append(data.decode('latin-1'))
    if b'IDAT' not in seen or seen[-1] != b'IEND':
        raise _DamagedError
    if None in texts:
        raise _UncheckedError
    return [text for text in texts if text is not None]


def classify_file(form: FileForm, raw: bytes) -> FileVerdict:
    """Judge one file from its form and bytes, saying only its state and, when it does not pass, why."""
    if not raw:
        return FileVerdict('missing', 'empty')
    if form == 'png' and raw[:8] != _PNG_SIGNATURE:
        return FileVerdict('missing', 'not_png')
    try:
        if form == 'png':
            texts = _png_texts(raw)
        elif form == 'txt':
            texts = [raw.decode('utf-8')]
        else:
            raise ValueError(form)
    except _DamagedError:
        return FileVerdict('missing', 'png_damaged')
    except _UncheckedError:
        return FileVerdict('quarantined', 'unchecked')
    except UnicodeDecodeError:
        return FileVerdict('missing', 'not_text')
    if form == 'txt' and '\0' in texts[0]:
        return FileVerdict('missing', 'not_text')
    found = {kind for text in texts for kind, *_ in _matches(text)}
    reason = next((kind for kind in _KINDS if kind in found), None)
    return FileVerdict('quarantined' if reason else 'registered', reason)


def check_size(declared: int, received: int) -> Literal['check', 'conflict']:
    """Whether a file's bytes match the size its upload was opened with."""
    return 'check' if declared == received else 'conflict'


def pc_fail_reason(reason: str) -> str:
    """Keep a code-shaped failure reason the PC reported, and replace anything else."""
    return reason if _PC_REASON.fullmatch(reason) else 'reported_by_pc'
