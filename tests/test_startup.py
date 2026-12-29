import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

ROOT = Path(__file__).parent.parent

ALEMBIC = ("-m", "alembic")

START_APP = """
import json
from fastapi.testclient import TestClient
from app.main import app

with TestClient(app, headers={"x-api-key": "test-key"}) as client:
    logbooks = client.get("/v1/logbook").json()
    states = client.get("/v1/logbook/car/record/r1/state")
print(json.dumps([sorted(l["key"] for l in logbooks), states.json()]))
"""

WAIT_FOR_START = """
import app.main
print("ready", flush=True)
input()
"""

# Inserts a state the way version 0.5.6 stored it
INSERT_OLD_STATE = """
from sqlalchemy import text
from app.core.db import engine

with engine.begin() as connection:
    connection.execute(text(
        "INSERT INTO logbook (id, key) VALUES (:id, 'car')"
    ), {"id": LOGBOOK_ID})
    connection.execute(text(
        "INSERT INTO record_state (id, key, logbook_id, data, meta, created_at) "
        "VALUES (:id, 'r1', :logbook_id, :data, :meta, '2025-02-01 12:00:00+00:00')"
    ), {"id": STATE_ID, "logbook_id": LOGBOOK_ID, "data": '{"a": 1}', "meta": '{"user": "bob"}'})
"""


def insert_old_state() -> str:
    from app.core.db import engine

    # SQLite stores a UUID as text without dashes
    dash = "-" if engine.dialect.name == "postgresql" else ""
    logbook_id, state_id = (dash.join([d * 8, d * 4, d * 4, d * 4, d * 12]) for d in "12")
    return f"LOGBOOK_ID = '{logbook_id}'\nSTATE_ID = '{state_id}'\n{INSERT_OLD_STATE}"


def test_empty_database_is_set_up(run_python):
    # The second start finds the tables and logbooks of the first
    for _ in range(2):
        logbooks, _ = json.loads(run_python("-c", START_APP))
        assert logbooks == ["car", "wheel"]


@pytest.mark.parametrize("revision", [None, "1cbe38df0a0a"])
def test_workers_can_start_at_the_same_time(run_python, empty_database, revision):
    if revision:
        run_python(*ALEMBIC, "upgrade", revision)

    workers = [
        subprocess.Popen(
            [sys.executable, "-c", WAIT_FOR_START + START_APP],
            cwd=ROOT,
            env=empty_database,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(4)
    ]
    # Importing takes a different time in every process, so wait for all of them
    for worker in workers:
        assert worker.stdout.readline() == "ready\n"
    for worker in workers:
        worker.stdin.write("start\n")
        worker.stdin.flush()
    results = [worker.communicate(timeout=60) for worker in workers]

    for worker, (output, errors) in zip(workers, results):
        assert worker.returncode == 0, errors
        assert json.loads(output)[0] == ["car", "wheel"]


def test_database_of_the_previous_version_is_upgraded(run_python):
    run_python(*ALEMBIC, "upgrade", "1cbe38df0a0a")
    run_python("-c", insert_old_state())

    logbooks, [state] = json.loads(run_python("-c", START_APP))

    assert logbooks == ["car", "wheel"]
    assert state["id"] == "22222222-2222-2222-2222-222222222222"
    assert state["data"] == {"a": 1}
    assert state["meta"] == {"user": "bob"}
    assert state["schema_version"] is None
    assert datetime.fromisoformat(state["created_at"]) == datetime(
        2025, 2, 1, 12, tzinfo=timezone.utc
    )


def test_migrations_match_the_models(run_python):
    run_python(*ALEMBIC, "upgrade", "head")
    run_python(*ALEMBIC, "check")


def test_migrations_can_be_undone(run_python):
    run_python(*ALEMBIC, "upgrade", "head")
    run_python(*ALEMBIC, "downgrade", "base")
    run_python(*ALEMBIC, "upgrade", "head")


class TestSettings:
    @pytest.fixture
    def settings(self):
        from app.core.config import Settings

        def create(**values):
            defaults = {"SQLITE_PATH": None, "POSTGRES_SERVER": None}
            return Settings(_env_file=None, **(defaults | values))

        return create

    @pytest.mark.parametrize("api_key", [None, "changethis"])
    def test_production_needs_a_real_api_key(self, settings, api_key):
        with pytest.raises(ValueError):
            settings(ENVIRONMENT="production", API_KEY=api_key)

    def test_exactly_one_database_is_needed(self, settings):
        with pytest.raises(ValueError, match="No database set"):
            settings().SQLALCHEMY_DATABASE_URI
        with pytest.raises(ValueError, match="Only one database"):
            settings(
                SQLITE_PATH="/db.sqlite3", POSTGRES_SERVER="db"
            ).SQLALCHEMY_DATABASE_URI

    def test_postgres_encryption_is_part_of_the_url(self, settings):
        def query(**values):
            url = settings(
                POSTGRES_SERVER="db", POSTGRES_USER="rex", POSTGRES_DB="rex", **values
            ).SQLALCHEMY_DATABASE_URI
            return dict(make_url(url).query)

        assert query() == {}
        assert query(POSTGRES_SSLMODE="require") == {"sslmode": "require"}
        assert query(
            POSTGRES_SSLMODE="verify-full", POSTGRES_SSLROOTCERT="/my certs/ca&1.crt"
        ) == {"sslmode": "verify-full", "sslrootcert": "/my certs/ca&1.crt"}

    def test_unknown_postgres_encryption_is_rejected(self, settings):
        with pytest.raises(ValueError):
            settings(POSTGRES_SERVER="db", POSTGRES_SSLMODE="required")

    @pytest.mark.parametrize("value", ["car,wheel", "car, wheel"])
    def test_default_logbooks(self, settings, value):
        assert settings(DEFAULT_LOGBOOKS=value).DEFAULT_LOGBOOKS == ["car", "wheel"]


@pytest.mark.skipif(
    "POSTGRES_SERVER" not in os.environ, reason="SQLite has no connection to encrypt"
)
def test_required_encryption_has_no_fallback(empty_database, run_python):
    """Migrations and app only connect if the server supports encryption."""
    from app.core.db import engine

    with engine.connect() as connection:
        supported = connection.exec_driver_sql("SHOW ssl").scalar() == "on"
    empty_database["POSTGRES_SSLMODE"] = "require"
    connect = "from app.core.db import engine; engine.connect()"

    for arguments in ((*ALEMBIC, "upgrade", "head"), ("-c", connect)):
        if supported:
            run_python(*arguments)
        else:
            with pytest.raises(AssertionError, match="server does not support SSL"):
                run_python(*arguments)
