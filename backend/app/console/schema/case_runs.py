"""The latest run of each TC and every run of one TC, over all rounds of a project.

A field with a default is left out of the response until there is something to say; every other field is always sent.
"""

from typing import Literal
from uuid import UUID

from pydantic.json_schema import SkipJsonSchema

from backend.app.console.schema.runs import Attempt, Observation, RunAbortCause, RunStatus
from backend.app.console.schema.stream import CursorText
from backend.app.console.schema.timestamps import UtcOutput
from backend.common.schema import WireModel, WireOutput


class LatestRun(WireOutput):
    tc_id: UUID
    run_id: UUID
    status: RunStatus
    abort_cause: RunAbortCause | None
    requested_at: UtcOutput
    started_at: UtcOutput | None
    stopping: Literal[True] | SkipJsonSchema[None] = None
    exit_unconfirmed: Literal[True] | SkipJsonSchema[None] = None


class CaseRuns(WireOutput):
    cursor: str
    project_seq: int
    self_seq: int
    items: list[LatestRun]


class RunHistoryQuery(WireModel):
    page_after: CursorText | None = None


class HistoryTool(WireOutput):
    tool_id: UUID
    name: str
    revision: int


class RunHistoryItem(WireOutput):
    round_id: UUID
    round_no: int
    round_name: str | None
    tc_revision: int
    tools: list[HistoryTool]
    requested_model: str
    requested_at: UtcOutput
    ended_at: UtcOutput | None
    attempt: Attempt
    observations: list[Observation]


class RunHistory(WireOutput):
    cursor: str
    project_seq: int
    self_seq: int
    items: list[RunHistoryItem]
    next_page: str | None
