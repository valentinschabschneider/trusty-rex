from datetime import datetime, timedelta, timezone
from uuid import UUID
from typing import Literal

from fastapi import HTTPException, status
from sqlmodel import Session, col, delete, func, or_, select, update

from app.api.routes.schemas import MigratedState
from app.models import LogbookBase, RecordStateCreate

from .models import Logbook, RecordState, RecordStateBase


def create_logbook(db: Session, new_logbook: LogbookBase):
    existing_logbook = find_logbook(db, new_logbook.key)

    if existing_logbook:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Logbook already exists"
        )

    logbook = Logbook.model_validate(new_logbook)

    db.add(logbook)
    db.commit()
    db.refresh(logbook)

    return logbook


def find_logbook(db: Session, key: str):
    statement = select(Logbook).where(Logbook.key == key)
    return db.exec(statement).first()


def get_logbook(db: Session, key: str):
    logbook = find_logbook(db, key)

    if not logbook:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Logbook not found"
        )

    return logbook


def delete_logbook(db: Session, key: str):
    logbook = get_logbook(db, key)

    # Delete the states first, they reference the logbook by foreign key
    db.exec(delete(RecordState).where(RecordState.logbook_id == logbook.id))

    db.delete(logbook)

    db.commit()


def set_retention(db: Session, key: str, retention_days: int | None):
    logbook = get_logbook(db, key)
    logbook.retention_days = retention_days

    db.add(logbook)
    db.commit()
    db.refresh(logbook)

    return logbook


def delete_expired_states(db: Session):
    """Deletes all states that are older than the retention of their logbook."""
    now = datetime.now(tz=timezone.utc)
    deleted = 0

    statement = select(Logbook.id, Logbook.retention_days).where(
        col(Logbook.retention_days).is_not(None)
    )

    for logbook_id, retention_days in db.exec(statement).all():
        deleted += db.exec(
            delete(RecordState)
            .where(RecordState.logbook_id == logbook_id)
            .where(RecordState.created_at < now - timedelta(days=retention_days))
        ).rowcount

    db.commit()

    return deleted


def find_all_logbooks(db: Session):
    statement = select(Logbook)
    return db.exec(statement).all()


def find_all_record_keys(db: Session, logbook_key: str):
    logbook = get_logbook(db, logbook_key)

    statement = (
        select(RecordState.key, func.count(RecordState.id))
        .where(RecordState.logbook_id == logbook.id)
        .group_by(RecordState.key)
    )
    states = db.exec(statement).all()

    return [{"key": key, "amount_of_states": count} for key, count in states]


def delete_record(db: Session, logbook_key: str, record_key: str):
    logbook = get_logbook(db, logbook_key)

    statement = (
        select(RecordState)
        .where(RecordState.logbook_id == logbook.id)
        .where(RecordState.key == record_key)
    )
    states = db.exec(statement).all()

    if not states:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Record not found"
        )

    for state in states:
        db.delete(state)

    db.commit()


def create_record_state(
    db: Session,
    logbook_key: str,
    record_key: str,
    new_record_state: RecordStateCreate,
):
    logbook = get_logbook(db, logbook_key)

    record_state = RecordState.model_validate(
        new_record_state,
        update={
            "logbook_id": logbook.id,
            "key": record_key,
            "created_at": datetime.now(tz=timezone.utc),
        },
    )

    db.add(record_state)
    db.commit()
    db.refresh(record_state)

    return record_state


def keep_original(record_state: RecordState):
    if record_state.original_data is None:
        record_state.original_data = record_state.data
        record_state.original_meta = record_state.meta
        record_state.original_schema_version = record_state.schema_version


def update_record_state(
    db: Session,
    logbook_key: str,
    record_key: str,
    record_state_id: UUID,
    updated_record_state: RecordStateBase,
):
    record_state = get_record_state(db, logbook_key, record_key, record_state_id)

    keep_original(record_state)
    record_state.sqlmodel_update(updated_record_state.model_dump(exclude_unset=True))

    db.add(record_state)
    db.commit()
    db.refresh(record_state)

    return record_state


def find_logbook_states(
    db: Session,
    logbook_key: str,
    schema_version_below: int | None,
    after: UUID | None,
    limit: int,
):
    logbook = get_logbook(db, logbook_key)

    statement = select(RecordState).where(RecordState.logbook_id == logbook.id)

    if schema_version_below is not None:
        # States without a version were stored before versions were used
        statement = statement.where(
            or_(
                col(RecordState.schema_version).is_(None),
                col(RecordState.schema_version) < schema_version_below,
            )
        )

    if after is not None:
        statement = statement.where(RecordState.id > after)

    return db.exec(statement.order_by(RecordState.id).limit(limit)).all()


def migrate_states(
    db: Session,
    logbook_key: str,
    schema_version: int,
    migrated_states: list[MigratedState],
):
    # The engine runs in autocommit mode, but a batch has to be saved completely
    # or not at all, so this session needs a real transaction.
    db.connection(
        execution_options={
            "isolation_level": db.get_bind().dialect.default_isolation_level
        }
    )

    logbook = get_logbook(db, logbook_key)

    statement = (
        select(RecordState)
        .where(RecordState.logbook_id == logbook.id)
        .where(col(RecordState.id).in_([state.id for state in migrated_states]))
    )
    record_states = {state.id: state for state in db.exec(statement).all()}

    missing = [str(s.id) for s in migrated_states if s.id not in record_states]

    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Record states not found: {', '.join(missing)}",
        )

    for migrated_state in migrated_states:
        record_state = record_states[migrated_state.id]

        keep_original(record_state)
        record_state.data = migrated_state.data
        if migrated_state.meta is not None:
            record_state.meta = migrated_state.meta
        record_state.schema_version = schema_version
        db.add(record_state)

    db.commit()

    return len(migrated_states)


def discard_originals(db: Session, logbook_key: str, record_key: str | None = None):
    """Forgets what was stored before states were changed, keeps the states."""
    logbook = get_logbook(db, logbook_key)

    statement = (
        update(RecordState)
        .where(RecordState.logbook_id == logbook.id)
        .where(col(RecordState.original_data).is_not(None))
        .values(original_data=None, original_meta=None, original_schema_version=None)
    )

    if record_key is not None:
        statement = statement.where(RecordState.key == record_key)

    discarded = db.exec(statement).rowcount
    db.commit()

    return discarded


def delete_record_state(
    db: Session, logbook_key: str, record_key: str, record_state_id: UUID
):
    record_state = get_record_state(db, logbook_key, record_key, record_state_id)

    if not record_state:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Record state not found"
        )

    db.delete(record_state)
    db.commit()


def get_record_state(
    db: Session, logbook_key: str, record_key: str, record_state_id: UUID | Literal["latest"]
):
    logbook = get_logbook(db, logbook_key)

    if not isinstance(record_state_id, UUID):
        if record_state_id == "latest":
            return get_latest_record_state_or_raise(db, logbook_key, record_key)
        else:
            raise HTTPException(
                status_code=status. HTTP_406_NOT_ACCEPTABLE, detail="Record state not found"
            )

    statement = (
        select(RecordState)
        .where(RecordState.logbook_id == logbook.id)
        .where(RecordState.key == record_key)
        .where(RecordState.id == record_state_id)
    )

    state = db.exec(statement).first()

    if not state:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Record state not found"
        )

    return state


def get_latest_record_state(db: Session, logbook_key: str, record_key: str):
    logbook = get_logbook(db, logbook_key)

    statement = (
        select(RecordState)
        .where(RecordState.logbook_id == logbook.id)
        .where(RecordState.key == record_key)
        .order_by(RecordState.created_at.desc())
    )
    state = db.exec(statement).first()

    return state


def get_latest_record_state_or_raise(db: Session, logbook_key: str, record_key: str):
    state = get_latest_record_state(db, logbook_key, record_key)

    if not state:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Record state not found"
        )

    return state


def find_record_states(db: Session, logbook_key: str, record_key: str):
    logbook = get_logbook(db, logbook_key)

    record_states = (
        db.query(RecordState)
        .filter(RecordState.logbook_id == logbook.id)
        .filter(RecordState.key == record_key)
        .order_by(RecordState.key, RecordState.created_at)
        .all()
    )

    if not record_states:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Record not found"
        )

    return record_states
