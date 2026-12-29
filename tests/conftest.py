"""
The tests run the real app against a real database that is created for the run:
SQLite by default, or Postgres if TEST_POSTGRES_URL is set. An existing database
is never touched, TEST_POSTGRES_URL is only used to create new ones.
"""

import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).parent.parent
API_KEY = "test-key"
POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")


@contextmanager
def new_database() -> Iterator[dict[str, str]]:
    """Creates an empty database and yields the settings to connect to it."""
    if not POSTGRES_URL:
        with tempfile.TemporaryDirectory() as directory:
            # The app builds "sqlite://" + path, so an absolute path needs a
            # second slash in front.
            yield {"SQLITE_PATH": f"/{directory}/db.sqlite3"}
        return

    server = conninfo_to_dict(POSTGRES_URL)
    name = f"trusty_rex_test_{uuid4().hex}"

    with psycopg.connect(POSTGRES_URL, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield {
                "POSTGRES_SERVER": str(server["host"]),
                "POSTGRES_PORT": str(server.get("port", 5432)),
                "POSTGRES_USER": str(server["user"]),
                "POSTGRES_PASSWORD": str(server.get("password", "")),
                "POSTGRES_DB": name,
            }
        finally:
            connection.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


def app_environment(database: dict[str, str]) -> dict[str, str]:
    """The current environment, but with nothing of a real deployment in it."""
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("POSTGRES_", "SQLITE_", "DATABASE_"))
    }
    return environment | {
        "ENVIRONMENT": "dev",
        "API_KEY": API_KEY,
        "DEFAULT_LOGBOOKS": "car, wheel",
        **database,
    }


# The app reads its settings and creates the engine on import, so the
# environment has to be complete before any test module imports it.
_app_database = new_database()
_environment = app_environment(_app_database.__enter__())
os.environ.clear()
os.environ.update(_environment)
os.chdir(ROOT)


def pytest_unconfigure():
    from app.core.db import engine

    engine.dispose()
    _app_database.__exit__(None, None, None)


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, headers={"x-api-key": API_KEY}) as client:
        yield client


class Logbook:
    """Shortcuts for the requests that most tests need."""

    def __init__(self, client, key: str):
        self.client = client
        self.key = key
        self.url = f"/v1/logbook/{key}"

    def record_url(self, record: str = "r1") -> str:
        return f"{self.url}/record/{record}/state"

    def save(self, data, record: str = "r1", params: dict | None = None, **body) -> dict:
        response = self.client.post(
            self.record_url(record), params=params, json={"data": data, **body}
        )
        assert response.status_code == 200, response.text
        return response.json()

    def history(self, record: str = "r1", **params) -> list[dict]:
        response = self.client.get(self.record_url(record), params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def state(self, state_id: str, record: str = "r1") -> dict:
        response = self.client.get(f"{self.record_url(record)}/{state_id}")
        assert response.status_code == 200, response.text
        return response.json()

    def states(self, **params) -> list[dict]:
        response = self.client.get(f"{self.url}/state", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def migrate(self, schema_version, states: list[dict]):
        return self.client.patch(
            f"{self.url}/state",
            json={"schema_version": schema_version, "states": states},
        )


@pytest.fixture
def new_logbook(client):
    def create() -> Logbook:
        key = f"logbook-{uuid4()}"
        response = client.post("/v1/logbook", json={"key": key})
        assert response.status_code == 200, response.text
        return Logbook(client, key)

    return create


@pytest.fixture
def logbook(new_logbook) -> Logbook:
    return new_logbook()


@pytest.fixture
def empty_database() -> Iterator[dict[str, str]]:
    """Environment for a process that uses its own, still empty database."""
    with new_database() as database:
        yield app_environment(database)


@pytest.fixture
def run_python(empty_database):
    """Runs Python in its own process, on the empty database of the test."""

    def run(*arguments: str) -> str:
        result = subprocess.run(
            [sys.executable, *arguments],
            cwd=ROOT,
            env=empty_database,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    return run
