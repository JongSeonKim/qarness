"""Judge secrets in text and evidence files by the contract's own rows."""

import struct
import zlib

from itertools import starmap
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import pytest
import yaml

from backend.app.execution.domain import evidence

if TYPE_CHECKING:
    from collections.abc import Sequence

_TABLES = yaml.safe_load(
    (Path(__file__).resolve().parents[2] / 'fixtures/contracts/evidence.yaml').read_text(encoding='utf-8')
)


def _joined(parts: Sequence[str | dict[str, Any]]) -> str:
    return ''.join(part if isinstance(part, str) else part['s'] * part['n'] for part in parts)


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def _meta_chunk(kind: str, keyword: str | None, parts: Sequence[str | dict[str, Any]]) -> bytes:
    text, name = _joined(parts), (keyword or '').encode()
    if kind == 'tEXt':
        return _chunk(b'tEXt', name + b'\0' + text.encode('latin-1'))
    if kind == 'zTXt':
        return _chunk(b'zTXt', name + b'\0\0' + zlib.compress(text.encode('latin-1')))
    if kind == 'iTXt':
        return _chunk(b'iTXt', name + b'\0\0\0\0\0' + text.encode())
    if kind == 'iTXtz':
        return _chunk(b'iTXt', name + b'\0\1\0\0\0' + zlib.compress(text.encode()))
    return _chunk(b'eXIf', text.encode('latin-1'))


def _sample_png(meta: Sequence[Sequence[Any]] = (), damage: str | None = None) -> bytes:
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


def _content(spec: Any) -> bytes:
    if isinstance(spec, list):
        return _joined(spec).encode()
    if 'hex' in spec:
        return bytes.fromhex(spec['hex'])
    return _sample_png(**spec['png'])


@pytest.mark.parametrize(('kind', 'parts', 'masked'), _TABLES['secret_texts'])
def test_a_secret_in_text_is_found_and_masked(
    kind: str | None, parts: list[str | dict[str, Any]], masked: str | None
) -> None:
    """Mask each secret as the contract table writes and leave the rest as it was."""
    text = _joined(parts)
    expected = text if masked is None else masked

    assert evidence.secret_kind(text) == kind
    assert evidence.mask_text(text) == expected
    assert evidence.mask_text(expected) == expected
    assert evidence.secret_kind(expected) is None
    if text:
        assert evidence.classify_file('txt', text.encode()) == evidence.FileVerdict(
            'quarantined' if kind else 'registered', kind
        )


def test_the_quarantined_reasons_keep_the_rule_order() -> None:
    """Report the first rule that matched, then unchecked for a file that could not be scanned."""
    kinds = [row[0] for row in _TABLES['secret_texts'] if row[0] is not None]

    assert (*dict.fromkeys(kinds), 'unchecked') == evidence.QUARANTINED


@pytest.mark.parametrize(('form', 'spec', 'state', 'reason', 'answer'), _TABLES['evidence_files'])
def test_a_file_is_classified_as_the_table_says(
    form: evidence.FileForm,
    spec: Any,
    state: evidence.FileState,
    reason: str | None,
    answer: str,
) -> None:
    """Report only the state and the reason or kind code, and the answer a PC reads from it."""
    verdict = evidence.classify_file(form, _content(spec))

    assert verdict == evidence.FileVerdict(state, reason)
    assert evidence.UPLOAD_ANSWERS[verdict.state] == answer


@pytest.mark.parametrize(('declared', 'received', 'outcome'), _TABLES['evidence_sizes'])
def test_size_decides_whether_a_file_is_checked(
    declared: int, received: int, outcome: Literal['check', 'conflict']
) -> None:
    """Check the file only when the bytes received are the bytes the upload declared."""
    assert evidence.check_size(declared, received) == outcome


@pytest.mark.parametrize(('sent', 'stored'), _TABLES['pc_fail_reasons'])
def test_a_pc_fail_reason_is_stored_only_when_it_is_a_code(sent: str, stored: str) -> None:
    """Keep a code-shaped reason and replace anything else with the reported one."""
    assert evidence.pc_fail_reason(sent) == stored
