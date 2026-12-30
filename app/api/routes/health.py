import logging
from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select

from app.api.deps import DBSessionDep

logger = logging.getLogger(__name__)

# Not in the schema, because the generated clients have no use for it
router = APIRouter(include_in_schema=False)


class Health(BaseModel):
    status: Literal["ok", "database unavailable"]


@router.get("/health", response_model=Health)
def get_health(db: DBSessionDep, response: Response):
    """Needs no api key, so it must not reveal anything else."""
    try:
        db.exec(select(1))
    except SQLAlchemyError:
        logger.exception("The database is not available")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Health(status="database unavailable")

    return Health(status="ok")
