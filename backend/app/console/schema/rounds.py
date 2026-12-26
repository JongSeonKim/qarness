import re

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, Field, StringConstraints, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from backend.app.console.schema.accounts import EmailOutput
from backend.app.console.schema.catalog import CategoryIds, CategoryRef, sut_url
from backend.app.console.schema.inbox import InboxSummary
from backend.app.console.schema.runs import Attempt, Cleanup, RunDetail, RunProfiles, StopView
from backend.app.console.schema.timestamps import UtcOutput
from backend.common.response.contract_error import ContractError
from backend.common.schema import WireModel, WireOutput

Target = Annotated[str, StringConstraints(pattern=r'^[a-z][a-z0-9_]*$')]
Address = Annotated[str, StringConstraints(pattern=r'^https?://[^/?#@\s]+(?:[/?#]|$)'), AfterValidator(sut_url)]
Targets = Annotated[dict[Target, Address], Field(min_length=1)]


class ProfileRef(WireModel):
    profile_id: UUID
    revision: int = Field(ge=1, strict=True)


class ProfileChoices(WireModel):
    """The added profile to run each role with; a role left out or null uses its built-in default."""

    tc: UUID | None = None
    review: UUID | None = None


class MyProfiles(WireOutput):
    """The reader's own choices for a round; a role without one is null."""

    tc: UUID | None
    review: UUID | None


class ChooseProfile(WireModel):
    profile_id: UUID | None


class ChosenProfile(WireOutput):
    round_id: UUID
    role: Literal['tc', 'review']
    profile_id: UUID | None


class SeenProfiles(WireModel):
    """The profiles the confirmation showed; a role left out is not compared.

    A null review is the built-in review profile with no model.
    """

    tc: ProfileRef
    review: ProfileRef | None = None


class RoundCreate(WireModel):
    profiles: ProfileChoices | SkipJsonSchema[None] = None
    name: Annotated[str, Field(min_length=1, max_length=100)] | SkipJsonSchema[None] = None
    sut_version: str = Field(pattern=r'\S')
    tc_ids: list[UUID] = Field(json_schema_extra={'uniqueItems': True})
    assignee_ids: (
        Annotated[list[UUID], Field(min_length=1, json_schema_extra={'uniqueItems': True})] | SkipJsonSchema[None]
    ) = None
    defaults_revision: Annotated[int, Field(ge=0, strict=True)] | SkipJsonSchema[None] = None
    sut_urls: Targets | SkipJsonSchema[None] = None

    @model_validator(mode='after')
    def validate_selection(self) -> RoundCreate:
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError('Omit optional fields instead of sending null')
        if (self.defaults_revision is None) == (self.sut_urls is None):
            raise ValueError('Choose exactly one target source')
        if any(len(ids) != len(set(ids)) for ids in [self.tc_ids, self.assignee_ids or []]):
            raise ValueError('Duplicate selection')
        if '\x00' in self.sut_version or '\x00' in (self.name or ''):
            raise ValueError('NUL is not allowed')
        return self


class BatchItem(WireModel):
    tc_id: UUID
    item_key: UUID
    expected_attempt_no: int = Field(ge=0, strict=True)


class Batch(WireModel):
    expected_profiles: SeenProfiles
    items: list[BatchItem] = Field(min_length=1, json_schema_extra={'uniqueItems': True})

    @model_validator(mode='after')
    def validate_items(self) -> Batch:
        if any(len({getattr(item, key) for item in self.items}) != len(self.items) for key in ('tc_id', 'item_key')):
            raise ValueError('Duplicate selection')
        return self


class BatchResultItem(WireOutput):
    tc_id: UUID
    item_key: UUID
    state: Literal['pending', 'accepted', 'rejected']
    profiles: RunProfiles | SkipJsonSchema[None] = None
    run_id: UUID | SkipJsonSchema[None] = None
    attempt_no: int | SkipJsonSchema[None] = None
    error: ContractError | SkipJsonSchema[None] = None


class BatchResult(WireOutput):
    items: list[BatchResultItem]


class CancelWaiting(WireModel):
    expected_attempt_no: int = Field(ge=1, strict=True)


class WaitingCancelled(WireOutput):
    run_id: UUID
    status: Literal['aborted']
    abort_cause: Literal['waiting_cancelled']
    ended_at: UtcOutput


class Reason(WireModel):
    expected_attempt_no: int = Field(ge=1, strict=True)
    reason: str | None = None

    @field_validator('reason')
    @classmethod
    def normalize_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if '\x00' in value or any('\ud800' <= character <= '\udfff' for character in value):
            raise ValueError('NUL and unpaired surrogates are not allowed')
        return value if re.search(r'\S', value) else None


class StoredBatch(WireOutput):
    """What a batch request fixes before its items are settled.

    The profiles are as saved: the default effort of a model is filled in when each item is accepted.
    """

    # The requester's registration generation when the request was first recorded.
    generation: int | None
    profiles: RunProfiles


class Assignee(WireOutput):
    user_id: UUID
    email: EmailOutput


class RoundCaseItem(WireOutput):
    tc_id: UUID
    tc_key: str
    name: str


class RoundViewCase(RoundCaseItem):
    attempts: list[Attempt]


class RoundOption(RoundCaseItem):
    category_ids: CategoryIds


class RoundOptions(WireOutput):
    can_write_rounds: bool
    account_targets: list[Target]
    defaults_revision: int
    sut_urls: Targets | None
    cases: list[RoundOption]
    categories: list[CategoryRef] = Field(json_schema_extra={'uniqueItems': True})
    assignee_candidates: list[Assignee]

    @model_validator(mode='after')
    def listed_categories(self) -> RoundOptions:
        listed = {category.id for category in self.categories}
        if len(listed) != len(self.categories) or any(not listed.issuperset(case.category_ids) for case in self.cases):
            raise ValueError('Every selected category must be listed once')
        return self


class RoundCreated(WireOutput):
    my_profiles: MyProfiles
    round_id: UUID
    round_no: int
    assignees: list[Assignee]
    assignee_version: Literal[1]


class StoredCreation(WireOutput):
    profiles: MyProfiles
    round_no: int
    assignee_ids: list[UUID]
    assignee_version: Literal[1]


type RoundPhase = Literal['in_progress', 'awaiting_review', 'finalized']


class RoundQuery(WireModel):
    screen: Literal['S3', 'S4', 'S6', 'S7']
    # Compared with the phase of each listed round.
    filter: RoundPhase | None = None
    search: str | None = None
    round_id: UUID | None = None
    # The number of the round within the project, taken by S6 in place of the ID.
    round_no: int | None = Field(default=None, ge=1, le=2_147_483_647)
    run_id: UUID | None = None

    @model_validator(mode='after')
    def check_screen(self) -> RoundQuery:
        listing = self.screen in ('S3', 'S4')
        named = (self.round_id is not None) + (self.round_no is not None)
        if (
            (self.screen == 'S3' and self.model_fields_set != {'screen'})
            or named != (0 if listing else 1)
            or (self.screen == 'S7' and self.round_id is None)
            or (self.screen == 'S7') != (self.run_id is not None)
            or (not listing and (self.search is not None or self.filter is not None))
            or '\x00' in (self.search or '')
        ):
            raise ValueError('Invalid screen parameters')
        return self


class VerdictCounts(WireOutput):
    passed: int = Field(alias='PASS')
    failed: int = Field(alias='FAIL')
    blocked: int = Field(alias='BLOCKED')
    inconclusive: int = Field(alias='INCONCLUSIVE')


class CauseCounts(WireOutput):
    tc_defect: int
    tool_env: int
    agent_run: int


class RoundSummary(WireOutput):
    """The cases of a round counted by the newest attempt of each."""

    waiting: int
    running: int
    stopping: int
    unconfirmed: int
    ended: int
    unexecuted: int
    verdict_counts: VerdictCounts
    # Null, not zero, until there are AI reviews and human judgements to count.
    reviewing: int | None
    attention: int | None
    attention_pct: int | None
    unjudged_attention: int | None
    can_finalize: bool | None
    cause_counts: CauseCounts | None


class RoundView(WireOutput):
    round_id: UUID
    round_no: int
    name: str | None
    sut_version: str
    sut_urls: Targets
    created_by_email: EmailOutput
    assignees: list[Assignee]
    assignee_version: int
    tc_count: int
    created_at: UtcOutput
    last_activity_at: UtcOutput
    phase: RoundPhase
    version: int
    summary: RoundSummary
    assignee_replacement: Literal['access_lost', 'account_disabled'] | SkipJsonSchema[None] = None
    cases: list[RoundViewCase] | None = None
    my_profiles: MyProfiles | SkipJsonSchema[None] = None
    account_targets: list[Target] | SkipJsonSchema[None] = None


class ExecutionView(WireOutput):
    can_write_rounds: bool
    screen: Literal['S3', 'S4', 'S6', 'S7']
    # Where the change stream continues from the snapshot this was read in.
    cursor: str = Field(pattern=r'^[A-Za-z0-9_-]{1,1024}$')
    project_seq: int = Field(ge=0)
    self_seq: int = Field(ge=0)
    rounds: list[RoundView]
    detail: RunDetail | SkipJsonSchema[None] = None
    # The home screen only: when it was read, the reader's inbox and how many rounds are still open.
    as_of: UtcOutput | SkipJsonSchema[None] = None
    inbox: InboxSummary | SkipJsonSchema[None] = None
    open_round_count: int | SkipJsonSchema[None] = None


def unique_ids(ids: list[UUID]) -> list[UUID]:
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate selection')
    return ids


Selection = Annotated[
    list[UUID], Field(min_length=1, json_schema_extra={'uniqueItems': True}), AfterValidator(unique_ids)
]


class AddCases(WireModel):
    tc_ids: Selection


class ReplaceAssignees(WireModel):
    assignee_ids: Selection
    expected_assignee_version: int = Field(ge=1, strict=True)


class CasesAdded(WireOutput):
    added: list[UUID]
    existing: list[UUID]


class StoredTeam(WireOutput):
    assignee_ids: list[UUID]
    assignee_version: int
    version: int


class RoundAssignees(WireOutput):
    round_id: UUID
    assignees: list[Assignee]
    assignee_version: int
    version: int


RequestResult = (
    RoundCreated | ChosenProfile | CasesAdded | RoundAssignees | BatchResult | WaitingCancelled | StopView | Cleanup
)
