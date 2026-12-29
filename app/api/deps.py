from collections.abc import Generator
from dataclasses import dataclass
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader
from sqlmodel import Session

from app import crud
from app.core.config import settings
from app.core.db import engine

_api_key_header = APIKeyHeader(name="x-api-key", auto_error=False)


def get_db() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session


DBSessionDep = Annotated[Session, Depends(get_db)]


@dataclass(frozen=True)
class Caller:
    name: str
    # None means all logbooks, which only the main key has
    logbooks: frozenset[str] | None = None
    read_only: bool = False

    @property
    def is_main(self) -> bool:
        return self.logbooks is None

    def can_use(self, logbook_key: str) -> bool:
        return self.logbooks is None or logbook_key in self.logbooks


MAIN_CALLER = Caller(name="main")


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def get_caller(
    db: DBSessionDep, x_api_key: Annotated[str | None, Security(_api_key_header)]
) -> Caller:
    """The main key from the settings can do everything, other keys are limited."""
    if settings.API_KEY is None:
        return MAIN_CALLER

    if x_api_key:
        if compare_digest(x_api_key.encode(), settings.API_KEY.encode()):
            return MAIN_CALLER

        api_key = crud.find_api_key(db, x_api_key)

        if api_key:
            return Caller(
                name=api_key.name,
                logbooks=frozenset(api_key.logbooks),
                read_only=api_key.read_only,
            )

    raise _forbidden("Invalid api key")


CallerDep = Annotated[Caller, Depends(get_caller)]


def get_main_caller(caller: CallerDep) -> Caller:
    if not caller.is_main:
        raise _forbidden("Only the main api key can do this")
    return caller


def get_reader(logbook_key: str, caller: CallerDep) -> Caller:
    if not caller.can_use(logbook_key):
        raise _forbidden("This api key has no access to the logbook")
    return caller


def get_writer(caller: Annotated[Caller, Depends(get_reader)]) -> Caller:
    if caller.read_only:
        raise _forbidden("This api key is read-only")
    return caller


MainCallerDep = Annotated[Caller, Depends(get_main_caller)]
WriterDep = Annotated[Caller, Depends(get_writer)]
ReadAccess = Depends(get_reader)
