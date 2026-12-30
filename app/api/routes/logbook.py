from uuid import UUID
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status

from app import crud
from app.api.deps import CallerDep, DBSessionDep, MainCallerDep, ReadAccess, WriterDep
from app.models import LogbookBase, RecordState, RecordStateBase, RecordStateCreate
from app.utils import (
    DiffOptions,
    check_json,
    generate_diff,
    generate_diff_any,
    generate_diffs,
    has_changes,
)

from .schemas import (
    DiffDict,
    DiscardOriginalsResult,
    LogbookState,
    MigrateStates,
    MigrateStatesResult,
    OriginalRecordState,
    PreviewDiff,
    RecordStateAmount,
    RecordStateDiff,
    SavedRecordState,
    UpdateLogbook,
)

router = APIRouter(tags=["logbook"])

DiffOptionsDep = Annotated[DiffOptions, Depends()]


@router.post("/logbook", response_model=LogbookBase)
def create_logbook(
    logbook: LogbookBase,
    db: DBSessionDep,
    caller: MainCallerDep,
):
    return crud.create_logbook(db, logbook, caller.name)


@router.get("/logbook", response_model=list[LogbookBase])
def get_logbooks(
    db: DBSessionDep,
    caller: CallerDep,
):
    """The logbooks that the api key can use."""
    return [
        logbook
        for logbook in crud.find_all_logbooks(db)
        if caller.can_use(logbook.key)
    ]


@router.patch("/logbook/{logbook_key}", response_model=LogbookBase)
def update_logbook(
    logbook_key: str,
    updated_logbook: UpdateLogbook,
    db: DBSessionDep,
    caller: MainCallerDep,
):
    """Sets after how many days states are deleted, including the latest ones."""
    return crud.set_retention(
        db, logbook_key, updated_logbook.retention_days, caller.name
    )


@router.delete("/logbook/{logbook_key}")
def delete_logbook(
    logbook_key: str,
    db: DBSessionDep,
    caller: MainCallerDep,
):
    crud.delete_logbook(db, logbook_key, caller.name)

    return Response(status_code=status.HTTP_200_OK)


@router.get(
    "/logbook/{logbook_key}/state",
    response_model=list[LogbookState],
    dependencies=[ReadAccess],
)
def get_logbook_states(
    logbook_key: str,
    db: DBSessionDep,
    schema_version_below: Annotated[
        int | None,
        Query(
            ge=0,
            le=2**31 - 1,
            description="Only states with a lower schema version, or without one",
        ),
    ] = None,
    after: Annotated[
        UUID | None, Query(description="Id of the last state of the previous page")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    include_original: Annotated[
        bool,
        Query(description="Add what was stored before a state was first changed"),
    ] = False,
):
    """States of all records in a logbook, ordered by id."""
    return [
        LogbookState(
            **state.model_dump(),
            original=(
                OriginalRecordState(
                    data=state.original_data,
                    meta=state.original_meta,
                    schema_version=state.original_schema_version,
                )
                if include_original and state.original_data is not None
                else None
            ),
        )
        for state in crud.find_logbook_states(
            db, logbook_key, schema_version_below, after, limit
        )
    ]


@router.patch(
    "/logbook/{logbook_key}/state",
    response_model=MigrateStatesResult,
)
def migrate_logbook_states(
    logbook_key: str,
    migration: MigrateStates,
    db: DBSessionDep,
    caller: WriterDep,
):
    """Replaces the data of many states at once. Saves all of them or none."""
    for state in migration.states:
        check_json(state.data, state.meta)

    return MigrateStatesResult(
        updated=crud.migrate_states(
            db,
            logbook_key,
            migration.schema_version,
            migration.states,
            caller.name,
        )
    )


@router.delete(
    "/logbook/{logbook_key}/original",
    response_model=DiscardOriginalsResult,
)
def discard_logbook_originals(
    logbook_key: str,
    db: DBSessionDep,
    caller: WriterDep,
):
    """Deletes what was stored before states were changed, for a whole logbook."""
    return DiscardOriginalsResult(
        discarded=crud.discard_originals(db, logbook_key, caller.name)
    )


@router.delete(
    "/logbook/{logbook_key}/record/{record_key}/original",
    response_model=DiscardOriginalsResult,
)
def discard_record_originals(
    logbook_key: str,
    record_key: str,
    db: DBSessionDep,
    caller: WriterDep,
):
    """Deletes what was stored before states were changed, for one record."""
    return DiscardOriginalsResult(
        discarded=crud.discard_originals(db, logbook_key, caller.name, record_key)
    )


@router.get(
    "/logbook/{logbook_key}/record",
    response_model=list[RecordStateAmount],
    dependencies=[ReadAccess],
)
def get_records(
    logbook_key: str,
    db: DBSessionDep,
):
    return crud.find_all_record_keys(db, logbook_key)


@router.delete(
    "/logbook/{logbook_key}/record/{record_key}",
)
def delete_record(
    logbook_key: str,
    record_key: str,
    db: DBSessionDep,
    caller: WriterDep,
):
    crud.delete_record(db, logbook_key, record_key, caller.name)

    return Response(status_code=status.HTTP_200_OK)


@router.post(
    "/logbook/{logbook_key}/record/{record_key}/state",
    response_model=SavedRecordState,
    # Leaves out the diff if it was not asked for
    response_model_exclude_unset=True,
)
def create_record_state(
    logbook_key: str,
    record_key: Annotated[str, Path(max_length=255)],
    new_record_state: RecordStateCreate,
    db: DBSessionDep,
    caller: WriterDep,
    options: DiffOptionsDep,
    prevent_no_changes: bool = False,
    include_diff: Annotated[
        bool, Query(description="Return what changed since the previous state")
    ] = False,
):
    check_json(new_record_state.data, new_record_state.meta)

    latest_state = None

    if prevent_no_changes or include_diff:
        latest_state = crud.get_latest_record_state(db, logbook_key, record_key)

        if prevent_no_changes and latest_state is not None:
            diff = generate_diff_any(
                latest_state.data,
                new_record_state.data,
            )

            if len(diff.affected_paths) == 0:
                raise HTTPException(
                    status_code=status.HTTP_406_NOT_ACCEPTABLE,
                    detail="No changes detected",
                )

    saved = crud.create_record_state(db, logbook_key, record_key, new_record_state)
    result = SavedRecordState(**saved.model_dump())

    if include_diff:
        diff = (
            generate_diff(latest_state.data, new_record_state.data, options)
            if latest_state is not None
            else {}
        )
        # All fields have to be set, or the empty ones are left out too
        result.diff_to_previous = (
            DiffDict(**(DiffDict().model_dump() | diff)) if has_changes(diff) else None
        )

    return result


@router.get(
    "/logbook/{logbook_key}/record/{record_key}/state",
    response_model=list[RecordStateDiff],
    dependencies=[ReadAccess],
)
def get_record_states(
    logbook_key: str,
    record_key: str,
    db: DBSessionDep,
    options: DiffOptionsDep,
    limit: Annotated[
        int | None,
        Query(ge=1, le=1000, description="Only the newest states. All if omitted."),
    ] = None,
    before: Annotated[
        UUID | None,
        Query(
            description="Only states older than this one. "
            "Pass the id of the first state of a page to get the page before it."
        ),
    ] = None,
):
    """States of a record, oldest first, with what changed in each of them."""
    # One more, because the first state of a page needs its previous one
    states = crud.find_record_states(
        db, logbook_key, record_key, before, None if limit is None else limit + 1
    )
    diffs = generate_diffs(states, options)

    return diffs if limit is None else diffs[-limit:]


@router.get(
    "/logbook/{logbook_key}/record/{record_key}/state/{record_state_id}",
    response_model=RecordState,
    dependencies=[ReadAccess],
)
def get_record_state(
    logbook_key: str,
    record_key: str,
    record_state_id: UUID | Literal["latest"],
    db: DBSessionDep,
):
    return crud.get_record_state(
        db, logbook_key, record_key, record_state_id
    )


@router.put(
    "/logbook/{logbook_key}/record/{record_key}/state/{record_state_id}",
    response_model=RecordState,
)
def update_record_state(
    logbook_key: str,
    record_key: str,
    record_state_id: UUID,
    updated_record_state: RecordStateBase,
    db: DBSessionDep,
    caller: WriterDep,
):
    check_json(updated_record_state.data, updated_record_state.meta)

    return crud.update_record_state(
        db,
        logbook_key,
        record_key,
        record_state_id,
        updated_record_state,
        caller.name,
    )


@router.delete(
    "/logbook/{logbook_key}/record/{record_key}/state/{record_state_id}",
)
def delete_record_state(
    logbook_key: str,
    record_key: str,
    record_state_id: UUID,
    db: DBSessionDep,
    caller: WriterDep,
):
    crud.delete_record_state(
        db, logbook_key, record_key, record_state_id, caller.name
    )

    return Response(status_code=status.HTTP_200_OK)


@router.get(
    "/logbook/{logbook_key}/record/{record_key}/state/{record_state_id}/compare",
    response_model=DiffDict,
    dependencies=[ReadAccess],
)
def get_record_state_compare(
    logbook_key: str,
    record_key: str,
    record_state_id: UUID | Literal["latest"],
    other_record_state_id: UUID | Literal["latest"],
    db: DBSessionDep,
    options: DiffOptionsDep,
):
    return generate_diff(
        crud.get_record_state(db, logbook_key, record_key, record_state_id).data,
        crud.get_record_state(db, logbook_key, record_key, other_record_state_id).data,
        options,
    )


@router.post(
    "/logbook/{logbook_key}/record/{record_key}/state/preview-diff",
    response_model=DiffDict,
    dependencies=[ReadAccess],
)
def preview_diff(
    logbook_key: str,
    record_key: str,
    preview_diff_data: PreviewDiff,
    db: DBSessionDep,
    options: DiffOptionsDep,
):
    check_json(preview_diff_data.data)

    return generate_diff(
        crud.get_latest_record_state_or_raise(db, logbook_key, record_key).data,
        preview_diff_data.data,
        options,
    )
