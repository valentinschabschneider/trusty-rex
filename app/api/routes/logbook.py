from uuid import UUID
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status

from app import crud
from app.api.deps import AuthDep, DBSessionDep
from app.models import LogbookBase, RecordState, RecordStateBase, RecordStateCreate
from app.utils import (
    DiffNotation,
    deep_diff_to_dict,
    generate_diff,
    generate_diff_any,
    generate_diffs,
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
    UpdateLogbook,
)

router = APIRouter(tags=["logbook"])


@router.post("/logbook", response_model=LogbookBase, dependencies=[AuthDep])
def create_logbook(
    logbook: LogbookBase,
    db: DBSessionDep,
):
    return crud.create_logbook(db, logbook)


@router.get("/logbook", response_model=list[LogbookBase], dependencies=[AuthDep])
def get_logbooks(
    db: DBSessionDep,
):
    return crud.find_all_logbooks(db)


@router.patch(
    "/logbook/{logbook_key}", response_model=LogbookBase, dependencies=[AuthDep]
)
def update_logbook(
    logbook_key: str,
    updated_logbook: UpdateLogbook,
    db: DBSessionDep,
):
    """Sets after how many days states are deleted, including the latest ones."""
    return crud.set_retention(db, logbook_key, updated_logbook.retention_days)


@router.delete("/logbook/{logbook_key}", dependencies=[AuthDep])
def delete_logbook(
    logbook_key: str,
    db: DBSessionDep,
):
    crud.delete_logbook(db, logbook_key)

    return Response(status_code=status.HTTP_200_OK)


@router.get(
    "/logbook/{logbook_key}/state",
    response_model=list[LogbookState],
    dependencies=[AuthDep],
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
    dependencies=[AuthDep],
)
def migrate_logbook_states(
    logbook_key: str,
    migration: MigrateStates,
    db: DBSessionDep,
):
    """Replaces the data of many states at once. Saves all of them or none."""
    return MigrateStatesResult(
        updated=crud.migrate_states(
            db, logbook_key, migration.schema_version, migration.states
        )
    )


@router.delete(
    "/logbook/{logbook_key}/original",
    response_model=DiscardOriginalsResult,
    dependencies=[AuthDep],
)
def discard_logbook_originals(
    logbook_key: str,
    db: DBSessionDep,
):
    """Deletes what was stored before states were changed, for a whole logbook."""
    return DiscardOriginalsResult(discarded=crud.discard_originals(db, logbook_key))


@router.delete(
    "/logbook/{logbook_key}/record/{record_key}/original",
    response_model=DiscardOriginalsResult,
    dependencies=[AuthDep],
)
def discard_record_originals(
    logbook_key: str,
    record_key: str,
    db: DBSessionDep,
):
    """Deletes what was stored before states were changed, for one record."""
    return DiscardOriginalsResult(
        discarded=crud.discard_originals(db, logbook_key, record_key)
    )


@router.get(
    "/logbook/{logbook_key}/record",
    response_model=list[RecordStateAmount],
    dependencies=[AuthDep],
)
def get_records(
    logbook_key: str,
    db: DBSessionDep,
):
    return crud.find_all_record_keys(db, logbook_key)


@router.delete(
    "/logbook/{logbook_key}/record/{record_key}",
    dependencies=[AuthDep],
)
def delete_record(
    logbook_key: str,
    record_key: str,
    db: DBSessionDep,
):
    crud.delete_record(db, logbook_key, record_key)

    return Response(status_code=status.HTTP_200_OK)


@router.post(
    "/logbook/{logbook_key}/record/{record_key}/state",
    response_model=RecordState,
    dependencies=[AuthDep],
)
def create_record_state(
    logbook_key: str,
    record_key: str,
    new_record_state: RecordStateCreate,
    db: DBSessionDep,
    prevent_no_changes: bool = False,
):
    if prevent_no_changes:
        latest_state = crud.get_latest_record_state(db, logbook_key, record_key)

        if latest_state is not None:
            diff = generate_diff_any(
                latest_state.data,
                new_record_state.data,
            )

            if len(diff.affected_paths) == 0:
                raise HTTPException(
                    status_code=status.HTTP_406_NOT_ACCEPTABLE,
                    detail="No changes detected",
                )

    return crud.create_record_state(db, logbook_key, record_key, new_record_state)


@router.get(
    "/logbook/{logbook_key}/record/{record_key}/state",
    response_model=list[RecordStateDiff],
    dependencies=[AuthDep],
)
def get_record_states(
    logbook_key: str,
    record_key: str,
    db: DBSessionDep,
    notation: DiffNotation = DiffNotation.python,
):
    return generate_diffs(
        crud.find_record_states(db, logbook_key, record_key), notation
    )


@router.get(
    "/logbook/{logbook_key}/record/{record_key}/state/{record_state_id}",
    response_model=RecordState,
    dependencies=[AuthDep],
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
    dependencies=[AuthDep],
)
def update_record_state(
    logbook_key: str,
    record_key: str,
    record_state_id: UUID,
    updated_record_state: RecordStateBase,
    db: DBSessionDep,
):
    return crud.update_record_state(
        db, logbook_key, record_key, record_state_id, updated_record_state
    )


@router.delete(
    "/logbook/{logbook_key}/record/{record_key}/state/{record_state_id}",
    dependencies=[AuthDep],
)
def delete_record_state(
    logbook_key: str,
    record_key: str,
    record_state_id: UUID,
    db: DBSessionDep,
):
    crud.delete_record_state(db, logbook_key, record_key, record_state_id)

    return Response(status_code=status.HTTP_200_OK)


@router.get(
    "/logbook/{logbook_key}/record/{record_key}/state/{record_state_id}/compare",
    response_model=DiffDict,
    dependencies=[AuthDep],
)
def get_record_state_compare(
    logbook_key: str,
    record_key: str,
    record_state_id: UUID | Literal["latest"],
    other_record_state_id: UUID | Literal["latest"],
    db: DBSessionDep,
    notation: DiffNotation = DiffNotation.python,
):
    diff = generate_diff(
        crud.get_record_state(db, logbook_key, record_key, record_state_id),
        crud.get_record_state(db, logbook_key, record_key, other_record_state_id),
        notation,
    )

    return diff


@router.post(
    "/logbook/{logbook_key}/record/{record_key}/state/preview-diff",
    response_model=DiffDict,
    dependencies=[AuthDep],
)
def preview_diff(
    logbook_key: str,
    record_key: str,
    preview_diff_data: PreviewDiff,
    db: DBSessionDep,
    notation: DiffNotation = DiffNotation.python,
):
    diff = generate_diff_any(
        crud.get_latest_record_state_or_raise(db, logbook_key, record_key).data,
        preview_diff_data.data,
    )

    return deep_diff_to_dict(diff, notation)
