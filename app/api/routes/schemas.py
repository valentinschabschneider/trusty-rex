import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DiffDict(BaseModel):
    values_changed: list = []
    iterable_item_added: list = []
    iterable_item_removed: list = []
    dictionary_item_added: list = []
    dictionary_item_removed: list = []
    type_changes: list = []


class RecordStateAmount(BaseModel):
    key: str
    amount_of_states: int


class RecordStateDiff(BaseModel):
    id: uuid.UUID
    key: str
    data: dict | list
    meta: dict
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
