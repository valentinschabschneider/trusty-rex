import asyncio
import logging
import os
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager

from fastapi import FastAPI
from fastapi.concurrency import asynccontextmanager
from sqlmodel import Session, func, select
from tenacity import after_log, before_log, retry, stop_after_attempt, wait_fixed

from app.core.config import settings
from app.core.db import engine
from app.retention import delete_expired_states_regularly
from app.crud import SYSTEM_ACTOR, create_logbook, find_logbook
from app.models import LogbookBase

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

db_connect_max_tries = 60 * 5  # 5 minutes
db_connect_wait_seconds = 1

# Any number works, as long as all versions of the app use the same one
SETUP_LOCK_ID = 7823994201
SETUP_LOCK_TIMEOUT = 60 * 5  # 5 minutes


@asynccontextmanager
async def lifespan(app: FastAPI):
    with Session(engine) as db:
        check_db(db)

        # Every worker runs this, but only one may set up the database at a time
        with setup_lock():
            run_migrations()

            create_logbooks(db)

        retention = asyncio.create_task(delete_expired_states_regularly())

        yield

        retention.cancel()


@retry(
    stop=stop_after_attempt(db_connect_max_tries),
    wait=wait_fixed(db_connect_wait_seconds),
    before=before_log(logger, logging.INFO),
    after=after_log(logger, logging.WARN),
)
def check_db(db: Session):
    try:
        # Try to create session to check if DB is awake
        db.exec(select(1))
    except Exception as e:
        logger.error(e)
        raise e


@contextmanager
def setup_lock():
    """
    Lets other workers wait until this one has set up the database. The lock is
    also released if the process dies.
    """
    if engine.dialect.name == "postgresql":
        with engine.connect().execution_options(
            isolation_level=engine.dialect.default_isolation_level
        ) as connection:
            # Held until the end of the transaction
            connection.execute(select(func.pg_advisory_xact_lock(SETUP_LOCK_ID)))
            yield
    else:
        # The migrations need to write to the database, so it can't be locked
        # itself. Use a second, empty database next to it.
        with closing(
            sqlite3.connect(f"{engine.url.database}.lock", timeout=SETUP_LOCK_TIMEOUT)
        ) as connection:
            connection.execute("BEGIN EXCLUSIVE")
            yield


def run_migrations():
    """
    Runs Alembic database migrations using sys.executable and module execution.

    This method is more compatible with environments like Vercel where direct
    command execution might be restricted.
    """
    try:
        # Ensure the current directory is in the Python path
        current_dir = os.path.dirname(os.path.abspath(__file__))
        sys.path.insert(0, current_dir)

        # Use sys.executable to run the Alembic module
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            capture_output=True,
            text=True,
            check=True,
        )

        # Print the output if there's any
        if result.stdout:
            logger.info("Migration output: %s", result.stdout)

        logger.info("Migrations completed successfully!")

    except subprocess.CalledProcessError as e:
        logger.error(f"Migration failed. Error: {e}")
        logger.error("Standard output: %s", e.stdout)
        logger.error("Standard error: %s", e.stderr)
        raise
    except Exception as e:
        logger.error(f"An error occurred while running migrations: {e}")
        raise


def create_logbooks(db: Session):
    for key in settings.DEFAULT_LOGBOOKS:
        if find_logbook(db, key) is None:
            logger.info(f"Creating default logbook with key: {key}")
            create_logbook(db, LogbookBase(key=key), SYSTEM_ACTOR)
