from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from app.core.db import engine
from app.models import RecordState
from app.retention import run_retention


def change(logbook, state, data, record="r1"):
    response = logbook.client.put(
        f"{logbook.record_url(record)}/{state['id']}", json={"data": data, "meta": {}}
    )
    assert response.status_code == 200, response.text


def set_age(state, **age):
    with Session(engine) as db:
        stored = db.get(RecordState, UUID(state["id"]))
        stored.created_at = datetime.now(tz=timezone.utc) - timedelta(**age)
        db.add(stored)
        db.commit()


def set_retention(logbook, days):
    return logbook.client.patch(logbook.url, json={"retention_days": days})


class TestDiscardOriginals:
    @pytest.fixture
    def changed(self, logbook):
        for record in ("r1", "r2"):
            state = logbook.save({"name": "Anna"}, record=record, meta={"by": "bob"})
            change(logbook, state, {"name": "erased"}, record=record)
        return logbook

    def originals(self, logbook):
        return {
            state["key"]: state["original"] and state["original"]["data"]
            for state in logbook.states(include_original=True)
        }

    def test_of_a_record(self, client, changed):
        response = client.delete(f"{changed.url}/record/r1/original")

        assert response.json() == {"discarded": 1}
        assert self.originals(changed) == {"r1": None, "r2": {"name": "Anna"}}

    def test_of_a_logbook(self, client, changed, new_logbook):
        other = new_logbook()
        change(other, other.save({"name": "Anna"}), {"name": "erased"})

        response = client.delete(f"{changed.url}/original")

        assert response.json() == {"discarded": 2}
        assert self.originals(changed) == {"r1": None, "r2": None}
        assert self.originals(other) == {"r1": {"name": "Anna"}}

    def test_keeps_the_states(self, client, changed):
        client.delete(f"{changed.url}/original")

        assert [s["data"] for s in changed.states()] == [{"name": "erased"}] * 2

    def test_nothing_of_the_original_is_left_in_the_database(self, client, changed):
        client.delete(f"{changed.url}/original")

        with Session(engine) as db:
            for state in changed.states():
                stored = db.get(RecordState, UUID(state["id"]))
                assert stored.original_data is None
                assert stored.original_meta is None
                assert stored.original_schema_version is None

    def test_again_finds_nothing(self, client, changed):
        client.delete(f"{changed.url}/original")

        response = client.delete(f"{changed.url}/original")

        assert response.status_code == 200
        assert response.json() == {"discarded": 0}


class TestRetention:
    def test_old_states_are_deleted(self, logbook):
        old, recent = logbook.save({"a": 1}), logbook.save({"a": 2})
        set_age(old, days=30, minutes=1)
        set_age(recent, days=29, hours=23)
        assert set_retention(logbook, 30).json() == {
            "key": logbook.key,
            "retention_days": 30,
        }

        run_retention()

        assert [state["id"] for state in logbook.states()] == [recent["id"]]

    def test_latest_state_is_deleted_too(self, client, logbook):
        set_age(logbook.save({"a": 1}), days=2)
        set_retention(logbook, 1)

        run_retention()

        assert client.get(f"{logbook.url}/record").json() == []

    def test_only_applies_to_its_logbook(self, new_logbook):
        limited, unlimited = new_logbook(), new_logbook()
        set_age(limited.save({"a": 1}), days=1000)
        set_age(unlimited.save({"a": 1}), days=1000)
        set_retention(limited, 1)

        run_retention()

        assert limited.states() == []
        assert len(unlimited.states()) == 1

    def test_can_be_turned_off(self, logbook):
        set_age(logbook.save({"a": 1}), days=1000)
        set_retention(logbook, 1)
        assert set_retention(logbook, None).json()["retention_days"] is None

        run_retention()

        assert len(logbook.states()) == 1

    def test_can_be_set_on_creation(self, client):
        body = {"key": f"logbook-{uuid4()}", "retention_days": 7}

        assert client.post("/v1/logbook", json=body).json() == body
        assert body in client.get("/v1/logbook").json()

    @pytest.mark.parametrize(
        "body", [{}, {"retention_days": 0}, {"retention_days": -1}, {"retention_days": 36501}]
    )
    def test_invalid_values_change_nothing(self, client, logbook, body):
        set_retention(logbook, 5)

        assert client.patch(logbook.url, json=body).status_code == 422
        assert {"key": logbook.key, "retention_days": 5} in client.get("/v1/logbook").json()

    @pytest.mark.parametrize("days", [0, -1])
    def test_invalid_values_are_rejected_on_creation(self, client, days):
        body = {"key": f"logbook-{uuid4()}", "retention_days": days}

        assert client.post("/v1/logbook", json=body).status_code == 422

    def test_runs_in_the_background(self, run_python):
        """The app deletes expired states itself, and again after a failure."""
        run_python("-c", BACKGROUND)


BACKGROUND = """
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID
from fastapi.testclient import TestClient
from sqlmodel import Session
from app import retention
from app.core.db import engine
from app.main import app
from app.models import RecordState

retention.CHECK_INTERVAL_SECONDS = 0.05
real, calls = retention.delete_expired_states, []

def fails_first(db):
    calls.append(1)
    if len(calls) == 1:
        raise RuntimeError("database is gone")
    return real(db)

retention.delete_expired_states = fails_first

with TestClient(app, headers={"x-api-key": "test-key"}) as client:
    url = "/v1/logbook/car"
    client.patch(url, json={"retention_days": 1})
    state = client.post(url + "/record/r1/state", json={"data": {"a": 1}}).json()
    with Session(engine) as db:
        stored = db.get(RecordState, UUID(state["id"]))
        stored.created_at = datetime.now(tz=timezone.utc) - timedelta(days=2)
        db.add(stored)
        db.commit()
    deadline = time.monotonic() + 10
    while client.get(url + "/record").json() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert client.get(url + "/record").json() == []
    assert len(calls) > 1
"""


def test_database_errors_do_not_contain_stored_data(logbook):
    state = logbook.save({"name": "Anna"})

    with Session(engine) as db:
        stored = db.get(RecordState, UUID(state["id"]))
        db.add(
            RecordState(
                key=stored.key,
                logbook_id=stored.logbook_id,
                created_at=stored.created_at,
                data={"name": "Secret"},
            )
        )
        with pytest.raises(IntegrityError) as error:
            db.commit()

    assert "Secret" not in str(error.value)
