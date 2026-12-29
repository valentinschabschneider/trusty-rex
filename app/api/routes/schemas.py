import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DiffDict(BaseModel):
    values_changed: list = []
    iterable_item_added: list = []
    iterable_item_removed: list = []
    dictionary_item_added: list = []
    dictionary_item_removed: list = []
    type_changes: list = []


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
