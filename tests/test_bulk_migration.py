from uuid import uuid4

import pytest


def rename(state):
    return {"id": state["id"], "data": {"new": state["data"]["old"]}}


class TestListStates:
    def test_filters_by_schema_version(self, logbook):
        for version in (None, 0, 1, 2, 3):
            logbook.save({"old": version}, record=f"r{version}", schema_version=version)

        def versions(**params):
            return {state["schema_version"] for state in logbook.states(**params)}

        assert versions() == {None, 0, 1, 2, 3}
        assert versions(schema_version_below=2) == {None, 0, 1}
        assert versions(schema_version_below=0) == {None}

    def test_pages_contain_every_state_once(self, logbook):
        saved = {logbook.save({"old": i}, record=f"r{i % 3}")["id"] for i in range(7)}

        pages, after = [], None
        while page := logbook.states(limit=3, **({"after": after} if after else {})):
            pages.append([state["id"] for state in page])
            after = page[-1]["id"]

        assert [len(page) for page in pages] == [3, 3, 1]
        listed = [state_id for page in pages for state_id in page]
        assert len(listed) == len(set(listed))
        assert set(listed) == saved

    def test_original_is_only_returned_when_asked_for(self, logbook):
        changed = logbook.save({"old": 1}, record="changed")
        logbook.save({"old": 2}, record="unchanged")
        assert logbook.migrate(1, [rename(changed)]).status_code == 200

        assert all(state["original"] is None for state in logbook.states())
        originals = {
            state["key"]: state["original"]
            for state in logbook.states(include_original=True)
        }
        assert originals == {
            "changed": {"data": {"old": 1}, "meta": {}, "schema_version": None},
            "unchanged": None,
        }

    @pytest.mark.parametrize(
        "params", [{"limit": 0}, {"limit": 1001}, {"after": "x"}, {"schema_version_below": -1}]
    )
    def test_invalid_parameters(self, client, logbook, params):
        assert client.get(f"{logbook.url}/state", params=params).status_code == 422


class TestMigrateStates:
    def test_replaces_data_and_keeps_the_rest(self, logbook):
        first = logbook.save({"old": 1}, record="r1", meta={"user": "bob"})
        second = logbook.save({"old": 2}, record="r2", schema_version=1)
        untouched = logbook.save({"old": 3}, record="r2", schema_version=1)

        response = logbook.migrate(
            2, [rename(first), rename(second) | {"meta": {"migrated": True}}]
        )

        assert response.status_code == 200, response.text
        assert response.json() == {"updated": 2}
        assert logbook.state(first["id"], "r1") == first | {
            "data": {"new": 1},
            "schema_version": 2,
        }
        assert logbook.state(second["id"], "r2") == second | {
            "data": {"new": 2},
            "meta": {"migrated": True},
            "schema_version": 2,
        }
        assert logbook.state(untouched["id"], "r2") == untouched
        assert [s["id"] for s in logbook.states(schema_version_below=2)] == [
            untouched["id"]
        ]

    def test_comparisons_work_across_schemas_afterwards(self, client, logbook):
        old = logbook.save({"old": 1})
        assert logbook.migrate(2, [rename(old)]).status_code == 200

        response = client.post(
            logbook.record_url(),
            params={"prevent_no_changes": True},
            json={"data": {"new": 1}, "schema_version": 2},
        )
        assert response.status_code == 406

        logbook.save({"new": 2}, schema_version=2)
        diff = logbook.history(notation="dot")[1]["diff_to_previous"]
        assert {name: paths for name, paths in diff.items() if paths} == {
            "values_changed": ["new"]
        }

    @pytest.mark.parametrize("data", [{}, [], {"old": 1}])
    def test_second_migration_keeps_the_first_original(self, logbook, data):
        state = logbook.save(data, meta={"user": "bob"}, schema_version=0)

        for version in (1, 2):
            response = logbook.migrate(
                version, [{"id": state["id"], "data": {"v": version}, "meta": {}}]
            )
            assert response.status_code == 200, response.text

        [listed] = logbook.states(include_original=True)
        assert listed["data"] == {"v": 2}
        assert listed["original"] == {
            "data": data,
            "meta": {"user": "bob"},
            "schema_version": 0,
        }

    def test_one_unknown_state_saves_nothing(self, new_logbook):
        logbook, other = new_logbook(), new_logbook()
        state = logbook.save({"old": 1})
        foreign = other.save({"old": 2})
        missing = str(uuid4())

        response = logbook.migrate(
            2, [rename(state), rename(foreign), {"id": missing, "data": {}}]
        )

        assert response.status_code == 404
        assert foreign["id"] in response.json()["detail"]
        assert missing in response.json()["detail"]
        assert state["id"] not in response.json()["detail"]
        assert logbook.state(state["id"]) == state
        assert other.state(foreign["id"]) == foreign

    def test_database_error_halfway_saves_nothing(self, client, logbook):
        """The engine runs in autocommit mode, so this needs a real transaction."""
        from sqlalchemy import event

        from app.core.db import engine

        states = [logbook.save({"old": i}, record=f"r{i}") for i in range(3)]
        updates = []

        def fail_after_first_row(conn, cursor, statement, parameters, context, many):
            if statement.startswith("UPDATE record_state"):
                # Write one row for real, then fail like a lost connection would
                first = parameters[0] if many else parameters
                cursor.execute(statement, first)
                updates.append(cursor.rowcount)
                raise RuntimeError("database failed")

        event.listen(engine, "before_cursor_execute", fail_after_first_row)
        try:
            with pytest.raises(RuntimeError, match="database failed"):
                logbook.migrate(2, [rename(state) for state in states])
        finally:
            event.remove(engine, "before_cursor_execute", fail_after_first_row)

        assert updates == [1]
        for state in states:
            assert logbook.state(state["id"], state["key"]) == state

        # The connection goes back to the pool and has to stay usable
        response = logbook.migrate(2, [rename(state) for state in states])
        assert response.json() == {"updated": 3}

    def test_largest_batch(self, client, logbook):
        from sqlmodel import Session

        from app.core.db import engine
        from app.crud import get_logbook
        from app.models import RecordState

        with Session(engine) as db:
            logbook_id = get_logbook(db, logbook.key).id
            db.add_all(
                RecordState(key=f"r{i}", logbook_id=logbook_id, data={"old": i})
                for i in range(1000)
            )
            db.commit()
        states = logbook.states(limit=1000)
        assert len(states) == 1000

        response = logbook.migrate(2, [rename(state) for state in states])

        assert response.json() == {"updated": 1000}
        assert logbook.states(schema_version_below=2) == []

    def test_invalid_requests(self, logbook):
        state = logbook.save({"old": 1})
        valid = rename(state)

        assert logbook.migrate(2, []).status_code == 422
        assert logbook.migrate(2, [valid, valid]).status_code == 422
        assert logbook.migrate(-1, [valid]).status_code == 422
        assert logbook.migrate(None, [valid]).status_code == 422
        assert logbook.migrate(2, [{"id": state["id"]}]).status_code == 422
        too_many = [{"id": str(uuid4()), "data": {}} for _ in range(1001)]
        assert logbook.migrate(2, too_many).status_code == 422
        assert logbook.state(state["id"]) == state
