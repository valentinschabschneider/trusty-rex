import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from app.core.db import engine


def test_health_needs_no_api_key(client):
    response = client.get("/health", headers={"x-api-key": ""})

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_unavailable_database_is_reported(client, monkeypatch):
    def fail(*args, **kwargs):
        raise OperationalError("select 1", {}, Exception("secret-host refused"))

    monkeypatch.setattr(Session, "exec", fail)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "database unavailable"}


@pytest.mark.skipif(
    engine.dialect.name != "postgresql", reason="SQLite has no connections to lose"
)
def test_lost_connections_are_replaced(client, logbook):
    logbook.save({"a": 1})

    with engine.connect() as connection:
        # Goes back into the pool, where the next request finds it
        with engine.connect() as lost:
            lost.execute(text("SELECT 1"))

        connection.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )
        )

        assert client.get("/health").status_code == 200
        assert logbook.save({"a": 2})["data"] == {"a": 2}
