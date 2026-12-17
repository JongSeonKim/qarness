from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DatabaseVersion:
    engine_version: str
    schema_revision: str
