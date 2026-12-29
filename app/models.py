import uuid
from datetime import datetime, timezone

from pydantic import ConfigDict
from sqlalchemy import TypeDecorator
from sqlmodel import Column, DateTime, JSON, Field, SQLModel, UniqueConstraint


def utc_now() -> datetime:
    return datetime.now(tz=timezone.utc)


class UtcDateTime(TypeDecorator):
    """
    SQLite does not store the time zone. Everything is saved in UTC, so a value
    that comes back without a time zone is in UTC.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class LogbookBase(SQLModel):
    key: str = Field(max_length=255, unique=True, index=True)
    retention_days: int | None = Field(
        default=None,
        ge=1,
        le=36500,
        description="States older than this are deleted. Kept forever if not set.",
    )


class Logbook(LogbookBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)


class ApiKey(SQLModel, table=True):
    """A key for one project. The main key from the settings is not stored."""

    __tablename__: str = "api_key"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(max_length=100, unique=True, index=True)
    key_hash: str = Field(max_length=64, unique=True, index=True)
    logbooks: list[str] = Field(sa_type=JSON)
    read_only: bool
    created_at: datetime = Field(
        sa_column=Column(UtcDateTime(), nullable=False),
        default_factory=utc_now,
    )


class Change(SQLModel, table=True):
    """Who changed or deleted what. Never contains the data itself."""

    __tablename__: str = "change_log"

    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime = Field(
        sa_column=Column(UtcDateTime(), nullable=False),
        default_factory=utc_now,
    )
    actor: str = Field(max_length=100)
    action: str = Field(max_length=50)
    logbook_key: str | None = Field(default=None, max_length=255, index=True)
    record_key: str | None = Field(default=None, max_length=255)
    record_state_id: uuid.UUID | None = Field(default=None)
    details: dict = Field(default={}, sa_type=JSON)


class RecordStateBase(SQLModel):
    data: dict | list = Field(sa_type=JSON)
    meta: dict = Field(default={}, sa_type=JSON)
    schema_version: int | None = Field(default=None, ge=0, le=2**31 - 1)

    model_config = ConfigDict(arbitrary_types_allowed=True)


class RecordStateCreate(RecordStateBase):
    created_at: datetime | None = Field(default=None)


class RecordState(RecordStateBase, table=True):
    __tablename__: str = "record_state"
    
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    key: str = Field(max_length=255)
    logbook_id: uuid.UUID = Field(foreign_key="logbook.id")
    created_at: datetime = Field(
        sa_column=Column(UtcDateTime(), nullable=False),
        default_factory=utc_now,
    )

    # What was stored before the state was first changed. Only set once the state
    # has been changed, and only returned when explicitly asked for.
    original_data: dict | list | None = Field(
        default=None, sa_column=Column(JSON(none_as_null=True)), exclude=True
    )
    original_meta: dict | None = Field(
        default=None, sa_column=Column(JSON(none_as_null=True)), exclude=True
    )
    original_schema_version: int | None = Field(default=None, exclude=True)

    __table_args__ = (
        UniqueConstraint("logbook_id", "key", "created_at", name="uq_record_state"),
    )
