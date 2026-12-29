from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlmodel import Session, select

from app import crud
from app.core.db import engine
from app.models import ApiKey, RecordState
from app.retention import run_retention

STATE_ID = "00000000-0000-0000-0000-000000000000"

READ = [
    ("GET", "/state", None),
    ("GET", "/record", None),
    ("GET", "/record/r1/state", None),
    ("GET", "/record/r1/state/latest", None),
    ("GET", "/record/r1/state/latest/compare?other_record_state_id=latest", None),
    ("POST", "/record/r1/state/preview-diff", {"data": {}}),
]
WRITE = [
    ("PATCH", "/state", {"schema_version": 1, "states": [{"id": STATE_ID, "data": {}}]}),
    ("DELETE", "/original", None),
    ("DELETE", "/record/r1/original", None),
    ("DELETE", "/record/missing", None),
    ("POST", "/record/r1/state", {"data": {}}),
    ("PUT", f"/record/r1/state/{STATE_ID}", {"data": {}}),
    ("DELETE", f"/record/r1/state/{STATE_ID}", None),
]
MAIN_ONLY = [
    ("POST", "/v1/logbook", {"key": "new"}),
    ("PATCH", "/v1/logbook/LOGBOOK", {"retention_days": 1}),
    ("DELETE", "/v1/logbook/LOGBOOK", None),
    ("POST", "/v1/api-key", {"name": "more", "logbooks": ["car"]}),
    ("GET", "/v1/api-key", None),
    ("DELETE", "/v1/api-key/any", None),
    ("GET", "/v1/change-log", None),
]


@pytest.fixture
def new_key(client):
    def create(*logbooks, **options) -> tuple[str, dict]:
        name = f"project-{uuid4()}"
        response = client.post(
            "/v1/api-key",
            json={"name": name, "logbooks": [l.key for l in logbooks], **options},
        )
        assert response.status_code == 200, response.text
        return name, {"x-api-key": response.json()["key"]}

    return create


def changes(client, logbook):
    response = client.get("/v1/change-log", params={"logbook_key": logbook.key})
    assert response.status_code == 200, response.text
    return response.json()


class TestApiKeys:
    @pytest.mark.parametrize(("method", "path", "body"), READ + WRITE)
    def test_only_reaches_its_logbooks(self, client, new_logbook, new_key, method, path, body):
        own, other = new_logbook(), new_logbook()
        own.save({"a": 1})
        other.save({"a": 1})
        _, headers = new_key(own)

        allowed = client.request(method, own.url + path, json=body, headers=headers)
        denied = client.request(method, other.url + path, json=body, headers=headers)

        assert allowed.status_code in (200, 404), allowed.text
        assert denied.status_code == 403
        assert len(other.states()) == 1

    @pytest.mark.parametrize(("method", "path", "body"), READ + WRITE)
    def test_read_only(self, client, logbook, new_key, method, path, body):
        logbook.save({"a": 1})
        _, headers = new_key(logbook, read_only=True)

        response = client.request(method, logbook.url + path, json=body, headers=headers)

        assert response.status_code == (200 if (method, path, body) in READ else 403)

    @pytest.mark.parametrize(("method", "path", "body"), MAIN_ONLY)
    def test_main_key_only(self, client, logbook, new_key, method, path, body):
        _, headers = new_key(logbook)

        response = client.request(
            method, path.replace("LOGBOOK", logbook.key), json=body, headers=headers
        )

        assert response.status_code == 403
        assert response.json() == {"detail": "Only the main api key can do this"}

    def test_every_endpoint_is_covered_above(self, client):
        """A new endpoint has to be added to one of the lists."""
        operations = sum(len(methods) for methods in client.app.openapi()["paths"].values())

        # GET /logbook has its own test
        assert operations == len(READ) + len(WRITE) + len(MAIN_ONLY) + 1

    def test_lists_only_its_logbooks(self, client, new_logbook, new_key):
        own, _ = new_logbook(), new_logbook()
        _, headers = new_key(own)

        listed = client.get("/v1/logbook", headers=headers).json()

        assert [item["key"] for item in listed] == [own.key]

    def test_revoked_key_stops_working(self, client, logbook, new_key):
        name, headers = new_key(logbook)
        assert client.get(f"{logbook.url}/record", headers=headers).status_code == 200

        assert client.delete(f"/v1/api-key/{name}").status_code == 200

        assert client.get(f"{logbook.url}/record", headers=headers).status_code == 403
        assert client.delete(f"/v1/api-key/{name}").status_code == 404

    def test_key_is_not_stored_or_listed(self, client, logbook, new_key):
        name, headers = new_key(logbook)

        [listed] = [k for k in client.get("/v1/api-key").json() if k["name"] == name]
        with Session(engine) as db:
            stored = db.exec(select(ApiKey).where(ApiKey.name == name)).one()

        assert set(listed) == {"name", "logbooks", "read_only", "created_at"}
        assert headers["x-api-key"] not in str(stored.model_dump())

    @pytest.mark.parametrize(
        ("change", "status"),
        [
            ({"name": "main"}, 422),
            ({"name": "System"}, 422),
            ({"name": "with space"}, 422),
            ({"name": ""}, 422),
            ({"logbooks": []}, 422),
            ({"logbooks": ["missing"]}, 404),
        ],
    )
    def test_invalid_keys_are_rejected(self, client, logbook, change, status):
        body = {"name": f"project-{uuid4()}", "logbooks": [logbook.key]} | change

        assert client.post("/v1/api-key", json=body).status_code == status
        assert body["name"] not in [k["name"] for k in client.get("/v1/api-key").json()]

    def test_name_is_unique(self, client, logbook, new_key):
        name, _ = new_key(logbook)

        response = client.post("/v1/api-key", json={"name": name, "logbooks": [logbook.key]})

        assert response.status_code == 409


class TestChangeLog:
    def test_names_the_key_and_the_change(self, client, logbook, new_key):
        name, headers = new_key(logbook)
        state = logbook.save({"name": "Anna"})
        url = f"{logbook.record_url()}/{state['id']}"

        client.put(url, json={"data": {"name": "Ben"}}, headers=headers)
        client.delete(url)

        deleted, updated, created = changes(client, logbook)
        assert (created["actor"], created["action"]) == ("main", "create_logbook")
        assert (updated["actor"], updated["action"]) == (name, "update_state")
        assert (deleted["actor"], deleted["action"]) == ("main", "delete_state")
        for change in (updated, deleted):
            assert change["record_key"] == "r1"
            assert change["record_state_id"] == state["id"]

    def test_never_contains_the_data(self, client, logbook):
        state = logbook.save({"name": "Secret"}, meta={"by": "Secret"})
        logbook.migrate(2, [{"id": state["id"], "data": {"name": "Secret2"}}])
        client.delete(f"{logbook.url}/original")
        client.delete(f"{logbook.url}/record/r1")

        logged = changes(client, logbook)

        assert [change["action"] for change in logged] == [
            "delete_record",
            "discard_originals",
            "migrate_state",
            "create_logbook",
        ]
        assert "Secret" not in str(logged)

    def test_survives_the_logbook(self, client, logbook):
        logbook.save({"a": 1})
        client.patch(logbook.url, json={"retention_days": 9})
        client.delete(logbook.url)

        deleted, retention, _ = changes(client, logbook)
        assert deleted["action"] == "delete_logbook"
        assert deleted["details"] == {"deleted_states": 1}
        assert retention["details"] == {"previous_days": None, "retention_days": 9}

    def test_expiry_is_logged_once(self, client, logbook):
        state = logbook.save({"a": 1})
        with Session(engine) as db:
            stored = db.get(RecordState, UUID(state["id"]))
            stored.created_at = datetime.now(tz=timezone.utc) - timedelta(days=2)
            db.add(stored)
            db.commit()
        client.patch(logbook.url, json={"retention_days": 1})

        run_retention()
        run_retention()

        expired = [c for c in changes(client, logbook) if c["action"] == "expire_states"]
        assert [(c["actor"], c["details"]["deleted_states"]) for c in expired] == [("system", 1)]

    def test_failed_requests_are_not_logged(self, client, logbook):
        state = logbook.save({"a": 1})
        before = changes(client, logbook)

        assert client.delete(f"{logbook.url}/record/missing").status_code == 404
        unknown = {"id": STATE_ID, "data": {}}
        valid = {"id": state["id"], "data": {}}
        assert logbook.migrate(2, [valid, unknown]).status_code == 404

        assert changes(client, logbook) == before

    def test_nothing_changes_without_a_log_entry(self, client, logbook, monkeypatch):
        """Both are saved together, so a failing log also stops the change."""
        logbook.save({"a": 1})
        real = crud.log_change

        def fail(db, *arguments, **values):
            real(db, *arguments, **values)
            db.flush()
            raise RuntimeError("log is broken")

        monkeypatch.setattr(crud, "log_change", fail)
        for path in ("", "/record/r1"):
            with pytest.raises(RuntimeError, match="log is broken"):
                client.delete(logbook.url + path)
        monkeypatch.undo()

        assert len(logbook.states()) == 1
        assert len(changes(client, logbook)) == 1

    def test_pages(self, client, logbook):
        for days in range(1, 5):
            client.patch(logbook.url, json={"retention_days": days})
        everything = changes(client, logbook)
        params = {"logbook_key": logbook.key, "limit": 2}

        first = client.get("/v1/change-log", params=params).json()
        second = client.get(
            "/v1/change-log", params=params | {"before": first[-1]["id"]}
        ).json()

        assert first + second == everything[:4]
