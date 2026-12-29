from uuid import uuid4

import pytest

STATE_ID = "00000000-0000-0000-0000-000000000000"


def test_create_and_list(client):
    key = f"logbook-{uuid4()}"

    response = client.post("/v1/logbook", json={"key": key})

    assert response.status_code == 200
    assert response.json() == {"key": key, "retention_days": None}
    assert {"key": key, "retention_days": None} in client.get("/v1/logbook").json()


def test_duplicate_is_rejected(client, logbook):
    response = client.post("/v1/logbook", json={"key": logbook.key})

    assert response.status_code == 409
    keys = [item["key"] for item in client.get("/v1/logbook").json()]
    assert keys.count(logbook.key) == 1


def test_delete_with_records(client, new_logbook):
    logbook, other = new_logbook(), new_logbook()
    logbook.save({"a": 1}, record="r1")
    logbook.save({"a": 2}, record="r2")
    kept = other.save({"a": 3})

    assert client.delete(logbook.url).status_code == 200

    assert client.get(f"{logbook.url}/record").status_code == 404
    assert other.state(kept["id"])["data"] == {"a": 3}

    # A new logbook with the same key starts empty
    assert client.post("/v1/logbook", json={"key": logbook.key}).status_code == 200
    assert client.get(f"{logbook.url}/record").json() == []


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("DELETE", "", None),
        ("PATCH", "", {"retention_days": 1}),
        ("DELETE", "/original", None),
        ("DELETE", "/record/r1/original", None),
        ("GET", "/state", None),
        ("PATCH", "/state", {"schema_version": 1, "states": [{"id": STATE_ID, "data": {}}]}),
        ("GET", "/record", None),
        ("DELETE", "/record/r1", None),
        ("POST", "/record/r1/state", {"data": {}}),
        ("GET", "/record/r1/state", None),
        ("GET", f"/record/r1/state/{STATE_ID}", None),
        ("GET", "/record/r1/state/latest", None),
        ("PUT", f"/record/r1/state/{STATE_ID}", {"data": {}}),
        ("DELETE", f"/record/r1/state/{STATE_ID}", None),
        ("GET", "/record/r1/state/latest/compare?other_record_state_id=latest", None),
        ("POST", "/record/r1/state/preview-diff", {"data": {}}),
    ],
)
def test_unknown_logbook(client, method, path, body):
    response = client.request(method, f"/v1/logbook/missing{path}", json=body)

    assert response.status_code == 404
    assert response.json() == {"detail": "Logbook not found"}


def test_every_endpoint_requires_the_api_key(client):
    checked = 0

    for path, methods in client.app.openapi()["paths"].items():
        for method in methods:
            for headers in ({"x-api-key": ""}, {"x-api-key": "wrong"}):
                response = client.request(method, path, headers=headers)
                assert response.status_code == 403, f"{method} {path}"
            checked += 1

    assert checked >= 14
