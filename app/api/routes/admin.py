from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app import crud
from app.api.deps import DBSessionDep, MainCallerDep

from .schemas import ApiKeyCreate, ApiKeyInfo, ChangeInfo, CreatedApiKey

router = APIRouter(tags=["admin"])


@router.post("/api-key", response_model=CreatedApiKey)
def create_api_key(new_api_key: ApiKeyCreate, db: DBSessionDep, caller: MainCallerDep):
    """Creates a key that can only use the given logbooks."""
    api_key, key = crud.create_api_key(db, new_api_key, caller.name)

    return CreatedApiKey(**api_key.model_dump(), key=key)


@router.get("/api-key", response_model=list[ApiKeyInfo])
def get_api_keys(db: DBSessionDep, caller: MainCallerDep):
    return crud.find_all_api_keys(db)


@router.delete("/api-key/{name}")
def delete_api_key(name: str, db: DBSessionDep, caller: MainCallerDep):
    crud.delete_api_key(db, name, caller.name)

    return Response(status_code=status.HTTP_200_OK)


@router.get("/change-log", response_model=list[ChangeInfo])
def get_change_log(
    db: DBSessionDep,
    caller: MainCallerDep,
    logbook_key: str | None = None,
    before: Annotated[
        int | None, Query(description="Id of the last change of the previous page")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
):
    """Who changed or deleted what, newest first. New states are not listed."""
    return crud.find_changes(db, logbook_key, before, limit)
