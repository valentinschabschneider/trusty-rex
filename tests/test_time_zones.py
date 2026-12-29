"""SQLite does not store time zones, but the API always has to return one."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlmodel import Session

from app.core.db import engine
from app.models import RecordState


def assert_is_now(created_at: str):
    # Fails with a TypeError if the time zone is missing
    age = datetime.now(timezone.utc) - datetime.fromisoformat(created_at)
    assert abs(age) < timedelta(minutes=1)


def test_states(client, logbook):
    saved = logbook.save({"a": 1})
    updated = client.put(
        f"{logbook.record_url()}/{saved['id']}", json={"data": {"a": 2}}
    )
    assert updated.status_code == 200, updated.text

    states = [
        saved,
        updated.json(),
        logbook.state(saved["id"]),
        logbook.state("latest"),
        *logbook.history(),
        *logbook.states(),
    ]

    assert len(states) == 6
    assert_is_now(saved["created_at"])
    assert {state["created_at"] for state in states} == {saved["created_at"]}


def test_api_keys(client, logbook):
    name = f"key-{uuid4()}"
    created = client.post("/v1/api-key", json={"name": name, "logbooks": [logbook.key]})
    assert created.status_code == 200, created.text

    [listed] = [k for k in client.get("/v1/api-key").json() if k["name"] == name]

    assert_is_now(created.json()["created_at"])
    assert listed["created_at"] == created.json()["created_at"]


def test_change_log(client, logbook):
    changes = client.get("/v1/change-log", params={"logbook_key": logbook.key}).json()

    assert [change["action"] for change in changes] == ["create_logbook"]
    assert_is_now(changes[0]["created_at"])


@pytest.mark.parametrize(
    "created_at",
    [
        datetime(2025, 2, 1, 12, tzinfo=timezone.utc),
        datetime(2025, 2, 1, 14, tzinfo=timezone(timedelta(hours=2))),
        datetime(2025, 2, 1, 12),
    ],
)
def test_times_are_stored_in_utc(logbook, created_at):
    state = logbook.save({"a": 1})
    with Session(engine) as db:
        stored = db.get(RecordState, UUID(state["id"]))
        stored.created_at = created_at
        db.add(stored)
        db.commit()

    returned = datetime.fromisoformat(logbook.state(state["id"])["created_at"])

    assert returned == datetime(2025, 2, 1, 12, tzinfo=timezone.utc)
