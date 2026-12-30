import random

import pytest

from app.utils import DiffOptions, generate_diff, generate_diff_any


def compare(client, logbook, old, new, **params) -> dict:
    """The diff of two states. Checks that all endpoints agree on it."""
    url = logbook.record_url()
    first = logbook.save(old)
    preview = client.post(f"{url}/preview-diff", params=params, json={"data": new})
    saved = logbook.save(new, params={"include_diff": True, **params})
    response = client.get(
        f"{url}/{first['id']}/compare",
        params={"other_record_state_id": saved["id"], **params},
    )
    assert response.status_code == 200, response.text
    diff = response.json()

    assert preview.json() == diff
    in_history = logbook.history(limit=1, **params)[0]["diff_to_previous"]
    assert in_history == saved["diff_to_previous"]
    assert in_history == (diff if any(diff.values()) else None)

    return diff


def change(path, type, old=None, new=None):
    return {"path": path, "type": type, "old": old, "new": new}


def test_values(client, logbook):
    diff = compare(
        client,
        logbook,
        {"price": 1, "wheels": [{"size": 16}], "note": None, "tags": ["a"], "x": 1},
        {"price": 2, "wheels": [{"size": "16"}], "owner": {"a": 1}, "tags": ["a", "b"], "x": 1},
        include_values=True,
        notation="dot",
    )

    assert diff["changes"] == [
        change("price", "changed", 1, 2),
        change("wheels[0].size", "changed", 16, "16"),
        change("owner", "added", new={"a": 1}),
        change("tags[1]", "added", new="b"),
        change("note", "removed"),
    ]
    assert diff["values_changed"] == ["price"]
    assert diff["type_changes"] == ["wheels[0].size"]


def test_no_changes(client, logbook):
    diff = compare(client, logbook, {"a": 1}, {"a": 1}, include_values=True)

    assert diff["changes"] == []


# old data, new data, changes in dot notation
MATCHED = {
    "first item removed": (
        {"w": [{"id": 1, "s": 1}, {"id": 2, "s": 2}]},
        {"w": [{"id": 2, "s": 2}]},
        [change("w[id=1]", "removed", old={"id": 1, "s": 1})],
    ),
    "item added in front and another changed": (
        {"w": [{"id": "a", "s": 1}]},
        {"w": [{"id": "b"}, {"id": "a", "s": 2}]},
        [
            change('w[id="a"].s', "changed", 1, 2),
            change('w[id="b"]', "added", new={"id": "b"}),
        ],
    ),
    "reordered and changed": (
        {"w": [{"id": 1, "s": 1}, {"id": 2, "s": 2}, {"id": 3}]},
        {"w": [{"id": 2, "s": 2}, {"id": 1, "s": 5}]},
        [
            change("w[id=1].s", "changed", 1, 5),
            change("w", "reordered", [1, 2], [2, 1]),
            change("w[id=3]", "removed", old={"id": 3}),
        ],
    ),
    "nested lists": (
        {"w": [{"id": 1, "t": [{"id": 7}, {"id": 8, "s": 1}]}, {"id": 2}]},
        {"w": [{"id": 1, "t": [{"id": 8, "s": 2}]}, {"id": 2}]},
        [
            change("w[id=1].t[id=8].s", "changed", 1, 2),
            change("w[id=1].t[id=7]", "removed", old={"id": 7}),
        ],
    ),
    "list as data": (
        [{"id": 1}, {"id": 2}],
        [{"id": 2}],
        [change("root[id=1]", "removed", old={"id": 1})],
    ),
    "from an empty list": (
        {"w": []},
        {"w": [{"id": 1}]},
        [change("w[id=1]", "added", new={"id": 1})],
    ),
    "1 and '1' are different": (
        {"w": [{"id": 1}]},
        {"w": [{"id": "1"}]},
        [
            change('w[id="1"]', "added", new={"id": "1"}),
            change("w[id=1]", "removed", old={"id": 1}),
        ],
    ),
    "by position without the field": (
        {"w": [{"id": 1, "s": 1}, {"s": 2}]},
        {"w": [{"s": 2}]},
        [
            change("w[0].s", "changed", 1, 2),
            change("w[0].id", "removed", old=1),
            change("w[1]", "removed", old={"s": 2}),
        ],
    ),
    "by position if not unique": (
        {"w": [{"id": 1, "s": 1}, {"id": 1, "s": 2}]},
        {"w": [{"id": 1, "s": 2}]},
        [
            change("w[0].s", "changed", 1, 2),
            change("w[1]", "removed", old={"id": 1, "s": 2}),
        ],
    ),
}


@pytest.mark.parametrize(("old", "new", "changes"), MATCHED.values(), ids=MATCHED.keys())
def test_match_by(client, logbook, old, new, changes):
    params = {"match_by": "id", "include_values": True, "notation": "dot"}

    assert compare(client, logbook, old, new, **params)["changes"] == changes


def test_reordering_is_a_change_of_the_list(client, logbook):
    diff = compare(
        client,
        logbook,
        {"w": [{"id": 1}, {"id": 2}]},
        {"w": [{"id": 2}, {"id": 1}]},
        match_by="id",
    )

    assert diff["values_changed"] == ["root['w']"]
    assert diff["changes"] is None


def test_python_notation_of_matched_items(client, logbook):
    diff = compare(
        client,
        logbook,
        {"it's": [{"id": 1, "s": 1}]},
        {"it's": [{"id": 1, "s": 2}]},
        match_by="id",
    )

    assert diff["values_changed"] == ["root[\"it's\"][id=1]['s']"]


def random_value(source: random.Random, depth: int = 3):
    kind = source.randrange(8 if depth else 6)
    if kind == 6:
        return [random_value(source, depth - 1) for _ in range(source.randrange(4))]
    if kind == 7:
        keys = source.sample(["a", "b", "it's", 'q"', "x.y", "1"], source.randrange(4))
        return {key: random_value(source, depth - 1) for key in keys}
    return source.choice([None, True, False, 0, 1, 2, 1.0, 1.5, "", "a", "b", "1"])


def test_unmatched_data_has_the_same_diff_as_without_matching():
    """The comparison for match_by must not differ from DeepDiff otherwise."""
    source = random.Random(1)

    for _ in range(3000):
        old, new = [random_value(source, 4) for _ in range(2)], [random_value(source, 4)]
        if source.random() < 0.7:
            new = [old[0], *new]
        expected = generate_diff(old, new, DiffOptions(include_values=True))
        actual = generate_diff(old, new, DiffOptions(include_values=True, match_by="id"))

        def by_path(diff):
            return sorted((repr(change) for change in diff["changes"]))

        assert by_path(actual) == by_path(expected), (old, new)
        assert (not expected["changes"]) == (not generate_diff_any(old, new).affected_paths)
