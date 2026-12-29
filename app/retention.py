import asyncio
import logging

from sqlmodel import Session

from app.core.db import engine
from app.crud import delete_expired_states

logger = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 60 * 60


def run_retention():
    with Session(engine) as db:
        deleted = delete_expired_states(db)

    if deleted:
        logger.info(f"Deleted {deleted} expired record states")


async def delete_expired_states_regularly():
    # Every worker runs this. That is harmless, the later ones find nothing left.
    while True:
        try:
            await asyncio.to_thread(run_retention)
        except Exception:
            # Has to keep running, the next check may work again
            logger.exception("Deleting expired record states failed")

        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
