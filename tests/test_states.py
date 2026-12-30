from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.models import RecordState


@pytest.mark.parametrize(
    "data",
    [
        {},
        [],
        [1, "two", None, {"three": 3}],
        {"nested": {"list": [{"a": [1.5, True, None]}]}, "text": "Größe 🦖 \"'"},
        {"big": 2**60, "1": "numeric key", "": "empty key"},
    ],
)
def test_data_is_returned_as_it_was_saved(logbook, data):
    state = logbook.save(data, meta={"user": "bob"})

    assert state["data"] == data
    assert logbook.state(state["id"]) == state
    assert logbook.history()[0]["data"] == data
    assert logbook.history()[0]["meta"] == {"user": "bob"}


def test_created_at_is_set_by_the_server(logbook):
    state = logbook.save({"a": 1}, created_at="2001-01-01T00:00:00Z")

    created_at = datetime.fromisoformat(state["created_at"])
    assert abs(datetime.now(timezone.utc) - created_at) < timedelta(minutes=1)


def test_json_without_content_type_is_accepted(client, logbook):
    request = client.build_request(
        "POST", logbook.record_url(), content=b'{"data": {"a": 1}}'
    )
    assert "content-type" not in request.headers

    response = client.send(request)

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {"a": 1}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"data": None},
        {"data": "text"},
        {"data": {}, "meta": []},
        {"data": {}, "schema_version": -1},
        {"data": {}, "schema_version": 2**31},
    ],
)
def test_invalid_state_is_rejected(client, logbook, body):
    assert client.post(logbook.record_url(), json=body).status_code == 422
    assert client.get(f"{logbook.url}/record").json() == []


def test_history_is_in_the_order_of_saving(logbook):
    saved = [logbook.save({"version": i})["id"] for i in range(5)]

    assert [state["id"] for state in logbook.history()] == saved
    assert logbook.state("latest")["id"] == saved[-1]


def test_reading_the_latest_state_loads_no_others(client, logbook):
    for i in range(3):
        logbook.save({"version": i})

    loaded = []

    def count(state, context):
        loaded.append(state.id)

    event.listen(RecordState, "load", count)
    try:
        latest = logbook.state("latest")
        logbook.save({"version": 3}, params={"prevent_no_changes": True})
    finally:
        event.remove(RecordState, "load", count)

    assert latest["data"] == {"version": 2}
    assert len(loaded) == 2


class TestHistoryPages:
    def test_pages_add_up_to_the_whole_history(self, logbook):
        for i in range(5):
            logbook.save({"version": i})
        logbook.save({"version": 0}, record="other")
        history = logbook.history()

        newest = logbook.history(limit=2)
        middle = logbook.history(limit=2, before=newest[0]["id"])
        oldest = logbook.history(limit=2, before=middle[0]["id"])

        # Includes the diffs, also of the first state of every page
        assert newest == history[3:]
        assert middle == history[1:3]
        assert oldest == history[:1]
        assert logbook.history(limit=2, before=oldest[0]["id"]) == []

    def test_limit_and_before_work_on_their_own(self, logbook):
        for i in range(3):
            logbook.save({"version": i})
        history = logbook.history()

        assert logbook.history(limit=3) == history
        assert logbook.history(limit=1000) == history
        assert logbook.history(before=history[2]["id"]) == history[:2]

    def test_invalid_pages_are_rejected(self, client, logbook):
        logbook.save({"a": 1})
        other = logbook.save({"a": 1}, record="other")
        url = logbook.record_url()

        assert client.get(url, params={"limit": 0}).status_code == 422
        assert client.get(url, params={"limit": 1001}).status_code == 422
        assert client.get(url, params={"before": "text"}).status_code == 422
        assert client.get(url, params={"before": str(uuid4())}).status_code == 404
        assert client.get(url, params={"before": other["id"]}).status_code == 404
        assert client.get(f"{url}x", params={"limit": 1}).status_code == 404


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("NaN", "Numbers must be finite"),
        ("-Infinity", "Numbers must be finite"),
        ("1e999", "Numbers must be finite"),
        (r'"\ud800"', "invalid Unicode"),
    ],
)
def test_values_that_are_not_json_are_rejected(client, logbook, value, message):
    state = logbook.save({"a": 1})
    url = logbook.record_url()
    data = f'{{"a": [{value}]}}'
    migrated = f'{{"id": "{state["id"]}", "data": {data}}}'

    for method, path, body in [
        ("POST", url, f'{{"data": {data}}}'),
        ("POST", url, f'{{"data": {{}}, "meta": {data}}}'),
        ("PUT", f"{url}/{state['id']}", f'{{"data": {data}}}'),
        ("POST", f"{url}/preview-diff", f'{{"data": {data}}}'),
        ("PATCH", f"{logbook.url}/state", f'{{"schema_version": 2, "states": [{migrated}]}}'),
    ]:
        response = client.request(method, path, content=body)

        assert response.status_code == 422, (method, path)
        assert message in response.json()["detail"]

    assert [s["data"] for s in logbook.history()] == [{"a": 1}]


def test_too_long_record_key_is_rejected(client, logbook):
    logbook.save({"a": 1}, record="k" * 255)

    response = client.post(logbook.record_url("k" * 256), json={"data": {"a": 1}})

    assert response.status_code == 422
    assert "255" in response.text


def test_records_and_logbooks_are_separate(client, new_logbook):
    logbook, other = new_logbook(), new_logbook()
    state = logbook.save({"a": 1}, record="r1")
    logbook.save({"a": 2}, record="r1")
    logbook.save({"b": 1}, record="r2")
    other.save({"c": 1}, record="r1")

    records = client.get(f"{logbook.url}/record").json()
    assert sorted(records, key=lambda record: record["key"]) == [
        {"key": "r1", "amount_of_states": 2},
        {"key": "r2", "amount_of_states": 1},
    ]
    assert [s["data"] for s in other.history("r1")] == [{"c": 1}]
    assert client.get(f"{logbook.record_url('r2')}/{state['id']}").status_code == 404
    assert client.get(f"{other.record_url('r1')}/{state['id']}").status_code == 404


def test_missing_states(client, logbook):
    url = logbook.record_url("missing")

    assert client.get(url).status_code == 404
    assert client.get(f"{url}/latest").status_code == 404
    assert client.get(f"{url}/{uuid4()}").status_code == 404
    assert client.get(f"{url}/not-a-uuid").status_code == 422
    assert client.put(f"{url}/{uuid4()}", json={"data": {}}).status_code == 404
    assert client.delete(f"{url}/{uuid4()}").status_code == 404
    assert client.delete(f"{logbook.url}/record/missing").status_code == 404


def test_delete_state(client, logbook):
    first = logbook.save({"a": 1})
    second = logbook.save({"a": 2})

    assert client.delete(f"{logbook.record_url()}/{second['id']}").status_code == 200

    assert [state["id"] for state in logbook.history()] == [first["id"]]
    assert logbook.state("latest")["id"] == first["id"]


def test_delete_record(client, logbook):
    logbook.save({"a": 1}, record="r1")
    logbook.save({"a": 2}, record="r1")
    logbook.save({"b": 1}, record="r2")

    assert client.delete(f"{logbook.url}/record/r1").status_code == 200

    assert client.get(logbook.record_url("r1")).status_code == 404
    assert len(logbook.history("r2")) == 1


class TestUpdate:
    def test_replaces_data(self, client, logbook):
        state = logbook.save({"a": 1}, meta={"user": "bob"}, schema_version=1)
        other = logbook.save({"a": 5})

        response = client.put(
            f"{logbook.record_url()}/{state['id']}",
            json={"data": {"b": 2}, "meta": {"user": "eve"}, "schema_version": 2},
        )

        assert response.status_code == 200, response.text
        expected = state | {
            "data": {"b": 2},
            "meta": {"user": "eve"},
            "schema_version": 2,
        }
        assert response.json() == expected
        assert logbook.state(state["id"]) == expected
        assert logbook.state(other["id"]) == other

    def test_keeps_what_is_not_sent(self, client, logbook):
        state = logbook.save({"a": 1}, meta={"user": "bob"}, schema_version=3)

        client.put(f"{logbook.record_url()}/{state['id']}", json={"data": {"a": 2}})

        assert logbook.state(state["id"]) == state | {"data": {"a": 2}}

    def test_keeps_the_first_original(self, client, logbook):
        state = logbook.save({"a": 1}, meta={"user": "bob"}, schema_version=1)

        for value in (2, 3):
            client.put(
                f"{logbook.record_url()}/{state['id']}",
                json={"data": {"a": value}, "meta": {}, "schema_version": value},
            )

        [listed] = logbook.states(include_original=True)
        assert listed["data"] == {"a": 3}
        assert listed["original"] == {
            "data": {"a": 1},
            "meta": {"user": "bob"},
            "schema_version": 1,
        }


class TestPreventNoChanges:
    PARAMS = {"prevent_no_changes": True}

    def test_same_data_is_rejected(self, client, logbook):
        logbook.save({"a": 1, "b": [1, 2]})

        response = client.post(
            logbook.record_url(), params=self.PARAMS, json={"data": {"b": [1, 2], "a": 1}}
        )

        assert response.status_code == 406
        assert response.json() == {"detail": "No changes detected"}
        assert len(logbook.history()) == 1

    def test_first_state_and_changes_are_saved(self, logbook):
        logbook.save({"a": 1}, params=self.PARAMS)
        logbook.save({"a": 2}, params=self.PARAMS)
        # Only the latest state counts, going back to an older one is a change
        logbook.save({"a": 1}, params=self.PARAMS)

        assert len(logbook.history()) == 3

    def test_same_data_is_saved_by_default(self, logbook):
        logbook.save({"a": 1})
        logbook.save({"a": 1})

        assert len(logbook.history()) == 2
