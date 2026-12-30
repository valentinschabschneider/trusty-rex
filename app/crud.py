from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID
from typing import Literal

from fastapi import HTTPException, status
from sqlmodel import Session, col, delete, func, or_, select, update

from app.api.routes.schemas import ApiKeyCreate, MigratedState
from app.models import LogbookBase, RecordStateCreate

from .models import ApiKey, Change, Logbook, RecordState, RecordStateBase

SYSTEM_ACTOR = "system"


def start_transaction(db: Session):
    """
    The engine runs in autocommit mode. Changes that belong together, such as a
    deletion and its entry in the change log, need a real transaction.
    """
    # The isolation level can only be set before the session uses its connection
    db.commit()
    db.connection(
        execution_options={
            "isolation_level": db.get_bind().dialect.default_isolation_level
        }
    )


def log_change(db: Session, actor: str, action: str, logbook_key: str | None, **values):
    db.add(Change(actor=actor, action=action, logbook_key=logbook_key, **values))


def create_logbook(db: Session, new_logbook: LogbookBase, actor: str):
    start_transaction(db)

    existing_logbook = find_logbook(db, new_logbook.key)

    if existing_logbook:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Logbook already exists"
        )

    logbook = Logbook.model_validate(new_logbook)

    db.add(logbook)
    log_change(db, actor, "create_logbook", logbook.key)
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


def delete_logbook(db: Session, key: str, actor: str):
    start_transaction(db)
    logbook = get_logbook(db, key)

    # Delete the states first, they reference the logbook by foreign key
    deleted = db.exec(
        delete(RecordState).where(RecordState.logbook_id == logbook.id)
    ).rowcount

    db.delete(logbook)
    log_change(db, actor, "delete_logbook", key, details={"deleted_states": deleted})

    db.commit()


def set_retention(db: Session, key: str, retention_days: int | None, actor: str):
    start_transaction(db)
    logbook = get_logbook(db, key)
    previous = logbook.retention_days
    logbook.retention_days = retention_days

    db.add(logbook)
    log_change(
        db,
        actor,
        "set_retention",
        key,
        details={"previous_days": previous, "retention_days": retention_days},
    )
    db.commit()
    db.refresh(logbook)

    return logbook


def delete_expired_states(db: Session):
    """Deletes all states that are older than the retention of their logbook."""
    now = datetime.now(tz=timezone.utc)
    total = 0

    statement = select(Logbook.id, Logbook.key, Logbook.retention_days).where(
        col(Logbook.retention_days).is_not(None)
    )

    for logbook_id, logbook_key, retention_days in db.exec(statement).all():
        start_transaction(db)
        deleted = db.exec(
            delete(RecordState)
            .where(RecordState.logbook_id == logbook_id)
            .where(RecordState.created_at < now - timedelta(days=retention_days))
        ).rowcount

        if deleted:
            log_change(
                db,
                SYSTEM_ACTOR,
                "expire_states",
                logbook_key,
                details={"deleted_states": deleted, "retention_days": retention_days},
            )

        db.commit()
        total += deleted

    return total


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


def delete_record(db: Session, logbook_key: str, record_key: str, actor: str):
    start_transaction(db)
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

    log_change(
        db,
        actor,
        "delete_record",
        logbook_key,
        record_key=record_key,
        details={"deleted_states": len(states)},
    )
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
    actor: str,
):
    start_transaction(db)
    record_state = get_record_state(db, logbook_key, record_key, record_state_id)

    keep_original(record_state)
    record_state.sqlmodel_update(updated_record_state.model_dump(exclude_unset=True))

    db.add(record_state)
    log_change(
        db,
        actor,
        "update_state",
        logbook_key,
        record_key=record_key,
        record_state_id=record_state_id,
    )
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
    actor: str,
):
    # A batch has to be saved completely or not at all
    start_transaction(db)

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
        log_change(
            db,
            actor,
            "migrate_state",
            logbook_key,
            record_key=record_state.key,
            record_state_id=record_state.id,
            details={"schema_version": schema_version},
        )

    db.commit()

    return len(migrated_states)


def discard_originals(
    db: Session, logbook_key: str, actor: str, record_key: str | None = None
):
    """Forgets what was stored before states were changed, keeps the states."""
    start_transaction(db)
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

    if discarded:
        log_change(
            db,
            actor,
            "discard_originals",
            logbook_key,
            record_key=record_key,
            details={"discarded": discarded},
        )

    db.commit()

    return discarded


def delete_record_state(
    db: Session, logbook_key: str, record_key: str, record_state_id: UUID, actor: str
):
    start_transaction(db)
    record_state = get_record_state(db, logbook_key, record_key, record_state_id)

    if not record_state:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Record state not found"
        )

    db.delete(record_state)
    log_change(
        db,
        actor,
        "delete_state",
        logbook_key,
        record_key=record_key,
        record_state_id=record_state_id,
    )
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
        # Without it, the database sends the whole history
        .limit(1)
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


def find_record_states(
    db: Session,
    logbook_key: str,
    record_key: str,
    before: UUID | None = None,
    limit: int | None = None,
):
    """
    The newest states of a record that are older than the given one, oldest first.
    """
    logbook = get_logbook(db, logbook_key)

    statement = (
        select(RecordState)
        .where(RecordState.logbook_id == logbook.id)
        .where(RecordState.key == record_key)
        .order_by(col(RecordState.created_at).desc())
        .limit(limit)
    )

    if before is not None:
        # Raises if the state does not exist
        next_state = get_record_state(db, logbook_key, record_key, before)
        statement = statement.where(RecordState.created_at < next_state.created_at)

    record_states = db.exec(statement).all()[::-1]

    # There is nothing before the first state, but the record exists
    if not record_states and before is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Record not found"
        )

    return record_states


def find_changes(
    db: Session, logbook_key: str | None, before: int | None, limit: int
):
    statement = select(Change)

    if logbook_key is not None:
        statement = statement.where(Change.logbook_key == logbook_key)

    if before is not None:
        statement = statement.where(Change.id < before)

    return db.exec(statement.order_by(col(Change.id).desc()).limit(limit)).all()


def hash_api_key(key: str) -> str:
    # The keys are long and random, so they need no salt or slow hash
    return sha256(key.encode()).hexdigest()


def find_api_key(db: Session, key: str):
    statement = select(ApiKey).where(ApiKey.key_hash == hash_api_key(key))
    return db.exec(statement).first()


def find_all_api_keys(db: Session):
    return db.exec(select(ApiKey).order_by(ApiKey.name)).all()


def create_api_key(db: Session, new_api_key: ApiKeyCreate, actor: str):
    """Returns the stored key and the key itself, which is not stored."""
    start_transaction(db)

    if db.exec(select(ApiKey).where(ApiKey.name == new_api_key.name)).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Api key already exists"
        )

    for logbook_key in new_api_key.logbooks:
        get_logbook(db, logbook_key)

    key = f"rex_{token_urlsafe(32)}"
    api_key = ApiKey(**new_api_key.model_dump(), key_hash=hash_api_key(key))

    db.add(api_key)
    log_change(
        db, actor, "create_api_key", None, details=new_api_key.model_dump(mode="json")
    )
    db.commit()
    db.refresh(api_key)

    return api_key, key


def delete_api_key(db: Session, name: str, actor: str):
    start_transaction(db)

    api_key = db.exec(select(ApiKey).where(ApiKey.name == name)).first()

    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Api key not found"
        )

    db.delete(api_key)
    log_change(db, actor, "delete_api_key", None, details={"name": name})
    db.commit()
