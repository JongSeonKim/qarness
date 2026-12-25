"""The signed-in person's work in every project and the slots of their PC.

A field with a default is left out of the response until there is something to say; every other field is always sent.
"""

from typing import Literal, Self
from uuid import UUID

from pydantic import model_validator
from pydantic.json_schema import SkipJsonSchema

from backend.app.console.schema.environment import Slots
from backend.app.console.schema.runs import DaemonConnection, Provider, ReviewWaitReason, TcWaitReason
from backend.app.console.schema.stream import CursorText
from backend.app.console.schema.timestamps import UtcOutput
from backend.common.schema import WireModel, WireOutput

type WorkloadView = Literal['summary', 'jobs']
type WorkloadPhase = Literal[
    'queued',
    'offered',
    'reserved',
    'starting',
    'executing',
    'reviewing',
    'stopping',
    'finishing',
    'exit_unconfirmed',
]


class WorkloadQuery(WireModel):
    view: WorkloadView = 'summary'
    page_after: CursorText | None = None

    @model_validator(mode='after')
    def page_the_jobs_only(self) -> Self:
        if self.page_after is not None and self.view != 'jobs':
            raise ValueError('Only the job list has pages')
        return self


class SlotWait(WireOutput):
    """Which limit a queued job waits for, judged with the profile frozen for it."""

    provider: Provider
    scope: Literal['pc', 'provider', 'both', 'unknown']


class WorkloadJob(WireOutput):
    job_id: UUID
    project_id: UUID
    project_name: str
    round_id: UUID
    round_no: int
    round_name: str | None
    tc_id: UUID
    tc_key: str
    tc_name: str
    run_id: UUID
    attempt_no: int
    role: Literal['tc', 'review']
    review_attempt_id: UUID | SkipJsonSchema[None] = None
    state: Literal['waiting', 'running']
    phase: WorkloadPhase
    since: UtcOutput
    wait_reason: TcWaitReason | ReviewWaitReason | None = None
    slot_wait: SlotWait | SkipJsonSchema[None] = None
    wait_provider: Provider | SkipJsonSchema[None] = None
    # The PC does not report which step it runs yet.
    active_step: None = None


class Workload(WireOutput):
    view: WorkloadView
    as_of: UtcOutput
    # Opens the personal stream of a screen with no project selected.
    cursor: str
    self_seq: int
    version: int
    connection: DaemonConnection
    slots: Slots | None
    running: int
    waiting: int
    # Both are counted within ``waiting``.
    waiting_review: int
    reserved: int
    items: list[WorkloadJob] | SkipJsonSchema[None] = None
    next_page: str | None = None
