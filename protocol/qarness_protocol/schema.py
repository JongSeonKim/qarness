"""Validation of the generated daemon schemas."""

from typing import TYPE_CHECKING

from jsonschema import Draft202012Validator

if TYPE_CHECKING:
    from jsonschema.protocols import Validator


def validator(schemas: dict[str, object], name: str) -> Validator:
    return Draft202012Validator(
        {**schemas, '$ref': f'#/$defs/{name}'},
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    )
