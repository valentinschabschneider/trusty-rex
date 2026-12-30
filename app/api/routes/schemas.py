import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)


class ValueChange(BaseModel):
    path: str
    type: Literal["changed", "added", "removed", "reordered"] = Field(
        description="Reordered lists only occur with match_by"
    )
    old: Any = Field(
        default=None, description="Null if added. For reordered, the matched fields."
    )
    new: Any = Field(
        default=None, description="Null if removed. For reordered, the matched fields."
    )


class DiffDict(BaseModel):
    values_changed: list = []
    iterable_item_added: list = []
    iterable_item_removed: list = []
    dictionary_item_added: list = []
    dictionary_item_removed: list = []
    type_changes: list = []
    changes: list[ValueChange] | None = Field(
        default=None, description="Everything above with values, for include_values"
    )


class UpdateLogbook(BaseModel):
    # Required, so that an empty request does not turn the retention off
    retention_days: int | None = Field(
        ge=1,
        le=36500,
        description="States older than this are deleted. Null keeps them forever.",
    )


class DiscardOriginalsResult(BaseModel):
    discarded: int


class RecordStateAmount(BaseModel):
    key: str
    amount_of_states: int


class RecordStateDiff(BaseModel):
    id: uuid.UUID
    key: str
    data: dict | list
    meta: dict
    schema_version: int | None
    created_at: datetime
    diff_to_previous: DiffDict | None
    hash: str

    model_config = ConfigDict(arbitrary_types_allowed=True)

    # @field_serializer("diff_to_previous")
    # def serialize_diff(self, diff: dict):
    #     if diff is None:
    #         return None

    #     return json.loads(diff.to_json())


class SavedRecordState(BaseModel):
    id: uuid.UUID
    logbook_id: uuid.UUID
    key: str
    data: dict | list
    meta: dict
    schema_version: int | None
    created_at: datetime
    diff_to_previous: DiffDict | None = Field(
        default=None,
        description="Only with include_diff. Null if nothing changed or there is "
        "no previous state.",
    )


class PreviewDiff(BaseModel):
    data: dict | list


class OriginalRecordState(BaseModel):
    data: dict | list
    meta: dict
    schema_version: int | None


class LogbookState(BaseModel):
    id: uuid.UUID
    key: str
    data: dict | list
    meta: dict
    schema_version: int | None
    created_at: datetime
    original: OriginalRecordState | None = None


class MigratedState(BaseModel):
    id: uuid.UUID
    data: dict | list
    meta: dict | None = Field(default=None, description="Left unchanged if omitted")


class MigrateStates(BaseModel):
    schema_version: int = Field(
        ge=0, le=2**31 - 1, description="Schema version of the migrated data"
    )
    states: list[MigratedState] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def _unique_ids(self):
        if len({state.id for state in self.states}) != len(self.states):
            raise ValueError("Every state can only be contained once")
        return self


class MigrateStatesResult(BaseModel):
    updated: int


class ApiKeyCreate(BaseModel):
    name: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9_.-]+$",
        description="Shown in the change log, for example the name of the project",
    )
    logbooks: list[Annotated[str, StringConstraints(max_length=255)]] = Field(
        min_length=1, description="The only logbooks that the key can use"
    )
    read_only: bool = False

    @field_validator("name")
    @classmethod
    def _not_reserved(cls, name: str):
        if name.lower() in ("main", "system"):
            raise ValueError("This name is reserved")
        return name


class ApiKeyInfo(BaseModel):
    name: str
    logbooks: list[str]
    read_only: bool
    created_at: datetime


class CreatedApiKey(ApiKeyInfo):
    key: str = Field(description="Only returned once, it cannot be read again")


class ChangeInfo(BaseModel):
    id: int
    created_at: datetime
    actor: str = Field(description="Name of the api key, 'main' or 'system'")
    action: str
    logbook_key: str | None
    record_key: str | None
    record_state_id: uuid.UUID | None
    details: dict
