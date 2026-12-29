import json

import pytest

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


def test_database_of_the_previous_version_is_upgraded(run_python):
    run_python(*ALEMBIC, "upgrade", "1cbe38df0a0a")
    run_python("-c", insert_old_state())

    logbooks, [state] = json.loads(run_python("-c", START_APP))

    assert logbooks == ["car", "wheel"]
    assert state["id"] == "22222222-2222-2222-2222-222222222222"
    assert state["data"] == {"a": 1}
    assert state["meta"] == {"user": "bob"}
    assert state["schema_version"] is None
    assert state["created_at"].startswith("2025-02-01T12:00:00")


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

    @pytest.mark.parametrize("value", ["car,wheel", "car, wheel"])
    def test_default_logbooks(self, settings, value):
        assert settings(DEFAULT_LOGBOOKS=value).DEFAULT_LOGBOOKS == ["car", "wheel"]
