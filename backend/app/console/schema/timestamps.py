import re

from datetime import datetime, timedelta
from typing import Annotated

from pydantic import BeforeValidator, Field


def require_utc_text(value: object) -> object:
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d(?:\.\d+)?Z', value):
        raise ValueError('UTC date-time ending in Z is required')
    return value


def _require_utc(value: object) -> object:
    if isinstance(value, datetime) and value.utcoffset() == timedelta(0):
        return value
    return require_utc_text(value)


UtcOutput = Annotated[datetime, BeforeValidator(_require_utc), Field(json_schema_extra={'pattern': 'Z$'})]
